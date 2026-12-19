"""The chat window rule: cache cost from the model's layout, the 10% speed
rule, the usable minimum, and the reply-first token budget."""
import pytest

from backend.services import context_budget
from backend.utils import ollama_resource_manager as orm

MIB = 1024 * 1024

# /api/show model_info fields as Ollama 0.40.21 reports them (2026-12-08).
QWEN3VL_8B_LAYOUT = {
    "block_count": 36, "attention.head_count": 32, "attention.head_count_kv": 8,
    "attention.key_length": 128, "attention.value_length": 128, "embedding_length": 4096,
}
GEMMA4_12B_LAYOUT = {
    "block_count": 48, "attention.head_count": 16,
    "attention.head_count_kv": ([8] * 5 + [1]) * 8,
    "attention.key_length": 512, "attention.value_length": 512,
    "attention.key_length_swa": 256, "attention.value_length_swa": 256,
    "attention.sliding_window": 1024,
    "attention.sliding_window_pattern": ([True] * 5 + [False]) * 8,
}
QWEN4_LAYOUT = {
    "block_count": 41, "attention.head_count": 16, "attention.head_count_kv": 2,
    "attention.key_length": 256, "attention.value_length": 256,
    "full_attention_interval": 4, "nextn_predict_layers": 1, "embedding_length": 2048,
}
QWEN4_INFO = {
    "size_mb": 35267.9, "parameter_count": 56_376_690_560, "native_context": 1_048_576,
    "architecture": "qwen4exp", "kv_layout": QWEN4_LAYOUT,
}
QWEN35_9B_INFO = {
    "size_mb": 6297.0, "parameter_count": 9_197_093_888, "native_context": 262_144,
    "architecture": "qwen35",
    "kv_layout": {"block_count": 33, "attention.head_count": 16, "attention.head_count_kv": 4,
                  "attention.key_length": 256, "attention.value_length": 256,
                  "full_attention_interval": 4, "nextn_predict_layers": 1},
}
GEMMA4_12B_INFO = {
    "size_mb": 7650.0, "parameter_count": 11_907_350_576, "native_context": 262_144,
    "architecture": "gemma4", "kv_layout": GEMMA4_12B_LAYOUT,
}


def _res(card_gb, ram_gb, free=0.95, ram_free=0.8):
    return {"gpu_free_mb": card_gb * 1024 * free, "gpu_total_mb": card_gb * 1024,
            "ram_free_mb": ram_gb * 1024 * ram_free, "ram_total_mb": ram_gb * 1024}


@pytest.fixture(autouse=True)
def _f16(monkeypatch):
    monkeypatch.delenv("OLLAMA_KV_CACHE_TYPE", raising=False)
    # Whether the search reranker is installed on this machine decides no test here.
    monkeypatch.setattr(orm, "_search_room_mb", lambda: 0.0)


class TestLayoutCost:
    """Checked against the runner's own llama_kv_cache lines."""

    def test_full_attention_model(self):
        per_token, fixed = orm.layout_kv_cost(QWEN3VL_8B_LAYOUT)
        assert per_token * 32768 == pytest.approx(4608.0)  # MiB at 32,768
        assert fixed == 0

    def test_sliding_window_layers_cost_a_fixed_window(self):
        per_token, fixed = orm.layout_kv_cost(GEMMA4_12B_LAYOUT)
        assert per_token * 32768 == pytest.approx(512.0)  # 8 full layers
        assert fixed == pytest.approx(40 * 8 * 512 * 2 * 2048 / MIB)

    def test_linear_attention_layers_keep_no_cache(self):
        per_token, _ = orm.layout_kv_cost(QWEN4_LAYOUT)
        # 10 full-attention layers plus the draft head: 80 + 8 MiB at 4,096.
        assert per_token * 4096 == pytest.approx(88.0)

    def test_q8_cache_halves_the_cost(self, monkeypatch):
        monkeypatch.setenv("OLLAMA_KV_CACHE_TYPE", "q8_0")
        per_token, _ = orm.layout_kv_cost(QWEN3VL_8B_LAYOUT)
        assert per_token * 32768 == pytest.approx(4608.0 * 1.0625 / 2)

    def test_family_margin_covers_the_qwen4_indexer(self):
        cost = orm.kv_cost("qwen4:35b-a3b", QWEN4_INFO)
        measured_mib_per_token = 7040 / 262144
        assert cost.source == "layout"
        assert cost.per_token_mb >= measured_mib_per_token

    def test_no_layout_falls_back_to_the_profile(self):
        info = {k: v for k, v in QWEN4_INFO.items() if k != "kv_layout"}
        assert orm.kv_cost("qwen4:35b-a3b", info).source == "profile"


class TestWindowRule:
    def test_qwen4_on_a_16gb_card_stops_at_the_speed_limit(self):
        live = {"gpu_free_mb": 13088.0, "gpu_total_mb": 16376.0, "ram_free_mb": 47050.0, "ram_total_mb": 60659.0}
        num_ctx = orm._size_num_ctx("qwen4:35b-a3b", QWEN4_INFO, live, log=False)
        # Measured: 32K costs 6.7% of decode speed, 128K 21%.
        assert 32768 <= num_ctx < 131072

    def test_a_model_that_fits_the_card_gets_the_ceiling(self):
        num_ctx = orm._size_num_ctx("gemma4:12b", GEMMA4_12B_INFO, _res(16, 64), log=False)
        assert num_ctx == orm.CHAT_WINDOW_CEILING

    def test_the_window_leaves_room_for_the_search_reranker(self, monkeypatch):
        monkeypatch.setattr(orm, "_search_room_mb", lambda: 2200.0)
        card = {"gpu_free_mb": 14721.0, "gpu_total_mb": 16311.0, "ram_free_mb": 100000.0, "ram_total_mb": 124000.0}
        assert orm._size_num_ctx("gemma4:12b", GEMMA4_12B_INFO, card, log=False) == 98304
        # A fuller card gives up more window, but never below SEARCH_ROOM_NUM_CTX for the reranker.
        fuller = dict(card, gpu_free_mb=13000.0)
        assert orm._size_num_ctx("gemma4:12b", GEMMA4_12B_INFO, fuller, log=False) == orm.SEARCH_ROOM_NUM_CTX

    def test_a_big_card_keeps_the_ceiling_beside_the_reranker(self, monkeypatch):
        monkeypatch.setattr(orm, "_search_room_mb", lambda: 2200.0)
        assert orm._size_num_ctx("gemma4:12b", GEMMA4_12B_INFO, _res(24, 64), log=False) == orm.CHAT_WINDOW_CEILING

    def test_the_usable_minimum_holds_where_memory_allows(self):
        # Every token past the floor pushes qwen3.5:9b's weights off an 8 GB card.
        num_ctx = orm._size_num_ctx("qwen3.5:9b", QWEN35_9B_INFO, _res(8, 16), log=False)
        assert num_ctx == orm.USABLE_NUM_CTX

    def test_more_memory_never_gives_a_model_that_fits_less(self):
        sizes = [orm._size_num_ctx("gemma4:12b", GEMMA4_12B_INFO, _res(card, 64), log=False)
                 for card in (12, 16, 24, 48)]
        assert sizes == sorted(sizes)

    def test_the_native_window_is_never_exceeded(self):
        info = dict(GEMMA4_12B_INFO, native_context=16384)
        assert orm._size_num_ctx("gemma4:12b", info, _res(48, 128), log=False) == 16384

    def test_weights_larger_than_memory_get_the_floor(self):
        assert orm._size_num_ctx("qwen4:35b-a3b", QWEN4_INFO, _res(8, 16), log=False) == orm.MIN_NUM_CTX


class TestReplyBudget:
    def test_reply_reserve_takes_what_is_asked_when_the_window_is_large(self):
        assert context_budget.reply_reserve(65536, 4096, 4096) == 8192

    def test_reply_reserve_is_a_share_of_a_small_window(self):
        assert context_budget.reply_reserve(8192, 4096, 4096) == int(8192 * context_budget.MAX_REPLY_SHARE)

    def test_reply_reserve_never_takes_more_than_half(self):
        assert context_budget.reply_reserve(1500, 4096) == 750

    def test_reply_budget_is_what_was_asked_when_it_fits(self):
        assert context_budget.reply_budget(65536, 3000, 8192, 8192) == 8192

    def test_reply_budget_shrinks_to_the_room_left(self):
        assert context_budget.reply_budget(8192, 6000, 8192, 1024) == 2192

    def test_reply_budget_keeps_the_reserve_when_the_estimate_overshoots(self):
        # qwen3.5:4b, 4,096 window: estimated 4,272, counted 2,330; was num_predict 1.
        reserve = context_budget.reply_reserve(4096, 1024, 0)
        assert context_budget.reply_budget(4096, 4272, 1024, reserve) == reserve

    def test_estimate_starts_cautious(self):
        messages = [{"role": "user", "content": "x" * 3000}]
        raw = context_budget.raw_tokens(messages)
        assert raw == 1000 + context_budget.MESSAGE_OVERHEAD_TOKENS
        assert context_budget.estimate("never-seen:model", messages) > raw

    def test_pictures_are_counted(self):
        messages = [{"role": "user", "content": "", "images": ["a", "b"]}]
        assert context_budget.raw_tokens(messages) >= 2 * context_budget.IMAGE_TOKENS

    def test_a_learned_ratio_scales_the_estimate(self):
        messages = [{"role": "user", "content": "x" * 3000}]
        context_budget._set_ratio_for_tests("ratio:test", 2.0)
        try:
            assert context_budget.estimate("ratio:test", messages) == 2 * context_budget.raw_tokens(messages) + 1
        finally:
            context_budget._reset_for_tests()

    def test_tests_never_learn_or_write(self):
        context_budget.observe("observe:test", 100, 500)
        assert context_budget.ratio("observe:test") == context_budget.STARTING_RATIO

    def test_filled_window(self):
        assert context_budget.filled_window(4096, 4060, 35)
        assert not context_budget.filled_window(32768, 4060, 4096)
