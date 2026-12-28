# SkinTokens / TokenRig, inference only.
#
# Adapted from VAST-AI-Research/SkinTokens (https://github.com/VAST-AI-Research/SkinTokens),
# MIT License, Copyright (c) 2025 VAST-AI-Research:
#
#   Permission is hereby granted, free of charge, to any person obtaining a copy
#   of this software and associated documentation files (the "Software"), to deal
#   in the Software without restriction, including without limitation the rights
#   to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
#   copies of the Software, and to permit persons to whom the Software is
#   furnished to do so, subject to the following conditions:
#
#   The above copyright notice and this permission notice shall be included in all
#   copies or substantial portions of the Software.
#
#   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
#   IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
#   FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
#   AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
#   LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
#   OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
#   SOFTWARE.
#
# Rewritten in plain torch (no Blender, diffusers, lightning, flash-attention or
# trimesh) and cut to what the published checkpoint needs to rig one mesh;
# module names follow the original so its weights load unchanged.
"""A skeleton and skin weights for a mesh: a point encoder and a Qwen3 decoder
write the joints and then four tokens per bone, and a skin decoder turns those
into a weight for every sampled point."""
from __future__ import annotations

import math

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

# The published checkpoint's layout.
WIDTH = 768            # skin encoder and decoder
HEADS = 12
LATENT = 512
MESH_WIDTH = 512       # mesh encoder
MESH_HEADS = 8
MESH_TOKENS = 512
LLM_WIDTH = 896
TOKENS_PER_BONE = 4
COND_TOKENS = 384
FSQ_LEVELS = (8, 8, 8, 8, 8)

# The skeleton's vocabulary: 256 coordinate steps over [-1, 1], then markers
# (between PAD and MIXED sit part and class markers this version never writes).
STEPS = 256
BRANCH, BOS, EOS, PAD = range(STEPS, STEPS + 4)
MIXED = STEPS + 10  # the class of a mesh that is not from one of the fixed avatar sets
SKELETON_VOCAB = STEPS + 11
SKIN_VOCAB = math.prod(FSQ_LEVELS)
STOP = SKELETON_VOCAB + SKIN_VOCAB
VOCAB = STOP + 1


def _attention(q, k, v):
    """(batch, length, heads, width) in and out."""
    q, k, v = (t.transpose(1, 2) for t in (q, k, v))
    return F.scaled_dot_product_attention(q, k.to(q.dtype), v.to(q.dtype)).transpose(1, 2).flatten(2)


def _farthest_points(points, count: int):
    """Indices of ``count`` points spread as far apart as possible, from the first one."""
    n = points.shape[0]
    chosen = torch.empty(count, dtype=torch.long, device=points.device)
    nearest = torch.full((n,), float("inf"), device=points.device)
    current = torch.zeros((), dtype=torch.long, device=points.device)
    for i in range(count):
        chosen[i] = current
        nearest = torch.minimum(nearest, ((points - points[current]) ** 2).sum(-1))
        current = nearest.argmax()
    return chosen


def _spread(cloud, count: int, seed: int = 0):
    """``count`` well-spread rows of a (points, features) cloud."""
    pick = np.random.default_rng(seed).choice(cloud.shape[0], count * 4, replace=count * 4 > cloud.shape[0])
    some = cloud[torch.from_numpy(pick).to(cloud.device)]
    return some[_farthest_points(some[:, :3].float(), count)]


class PointEmbedding(nn.Module):
    """Sines and cosines of a position; the skin network adds a phase-shifted
    copy to each (``phased``)."""

    def __init__(self, phased: bool, steps: int = 8):
        super().__init__()
        freqs = 2.0 ** torch.arange(steps, dtype=torch.float32)
        self.phased = phased
        # Rounded to half precision, as they were when the decoder was trained.
        self.register_buffer("frequencies", self._half(freqs * torch.pi) if phased else freqs, persistent=False)
        turn = torch.tensor([steps ** (1 - (i + 1) / steps) + (i + 1) / steps for i in range(steps)])
        self.register_buffer("phase", self._half(turn * 2 * torch.pi), persistent=False)

    @staticmethod
    def _half(x):
        return x.to(torch.bfloat16).float()

    def forward(self, x):
        x = x.float()
        angle = (x[..., None] * self.frequencies).flatten(-2)
        sin, cos = angle.sin(), angle.cos()
        if self.phased:
            shifted = (x[..., None] * torch.pi * 0.5 + self.phase).flatten(-2)
            sin, cos = sin + shifted.sin(), cos + shifted.cos()
        return torch.cat((x, sin, cos), dim=-1)


POINT_FEATURES = 3 * (8 * 2 + 1) + 3  # embedded position and the normal


class FloatNorm(nn.LayerNorm):
    """LayerNorm computed in float32 whatever the input is."""

    def forward(self, x):
        return F.layer_norm(x.float(), self.normalized_shape, self.weight.float(), self.bias.float(), self.eps).to(x.dtype)


class SkinAttention(nn.Module):
    def __init__(self, cross: bool):
        super().__init__()
        self.to_q = nn.Linear(WIDTH, WIDTH, bias=False)
        self.to_k = nn.Linear(WIDTH, WIDTH, bias=False)
        self.to_v = nn.Linear(WIDTH, WIDTH, bias=False)
        self.to_out = nn.ModuleList([nn.Linear(WIDTH, WIDTH)])
        self.norm_cross = nn.LayerNorm(WIDTH) if cross else None

    def forward(self, x, context=None):
        # The original joins the projections first and splits the heads after,
        # so one head reads a slice that crosses them; the weights expect that.
        size = WIDTH // HEADS
        if self.norm_cross is None:
            joined = torch.cat((self.to_q(x), self.to_k(x), self.to_v(x)), dim=-1).unflatten(-1, (HEADS, size * 3))
            q, k, v = joined.split(size, dim=-1)
        else:
            context = self.norm_cross(context)
            q = self.to_q(x).unflatten(-1, (HEADS, size))
            k, v = torch.cat((self.to_k(context), self.to_v(context)), dim=-1).unflatten(-1, (HEADS, size * 2)).split(size, dim=-1)
        return self.to_out[0](_attention(q, k, v))


class _Gelu(nn.Module):
    def __init__(self):
        super().__init__()
        self.proj = nn.Linear(WIDTH, WIDTH * 4)

    def forward(self, x):
        return F.gelu(self.proj(x))


class _FeedForward(nn.Module):
    def __init__(self):
        super().__init__()
        self.net = nn.ModuleList([_Gelu(), nn.Identity(), nn.Linear(WIDTH * 4, WIDTH)])

    def forward(self, x):
        return self.net[2](self.net[0](x))


class SkinBlock(nn.Module):
    def __init__(self, cross: bool):
        super().__init__()
        self.cross = cross
        if cross:
            self.norm2, self.attn2 = FloatNorm(WIDTH), SkinAttention(True)
        else:
            self.norm1, self.attn1 = FloatNorm(WIDTH), SkinAttention(False)
        self.norm3, self.ff = FloatNorm(WIDTH), _FeedForward()

    def forward(self, x, context=None):
        x = x + (self.attn2(self.norm2(x), context) if self.cross else self.attn1(self.norm1(x)))
        return x + self.ff(self.norm3(x))


class ConditionEncoder(nn.Module):
    def __init__(self):
        super().__init__()
        self.proj_in = nn.Linear(POINT_FEATURES, WIDTH)
        self.blocks = nn.ModuleList([SkinBlock(True), SkinBlock(False), SkinBlock(False)])
        self.norm_out = nn.LayerNorm(WIDTH)

    def forward(self, queries, cloud):
        x, cloud = self.proj_in(queries), self.proj_in(cloud)
        for block in self.blocks:
            x = block(x, cloud)
        return self.norm_out(x)


class SkinDecoder(nn.Module):
    def __init__(self):
        super().__init__()
        self.blocks = nn.ModuleList([SkinBlock(False) for _ in range(10)] + [SkinBlock(True)])
        self.proj_query = nn.Linear(POINT_FEATURES, WIDTH)
        self.norm_out = nn.LayerNorm(WIDTH)
        self.proj_out = nn.Linear(WIDTH, 1)

    def forward(self, x, queries):
        for block in self.blocks[:-1]:
            x = block(x)
        return self.proj_out(self.norm_out(self.blocks[-1](self.proj_query(queries), x))).sigmoid()


class _Codes(nn.Module):
    """Finite scalar quantization, the way back: a code number to its vector."""

    def __init__(self):
        super().__init__()
        self.project_out = nn.Linear(len(FSQ_LEVELS), LATENT)

    def forward(self, numbers):
        levels = torch.tensor(FSQ_LEVELS, device=numbers.device)
        basis = torch.cumprod(torch.tensor((1, *FSQ_LEVELS[:-1]), device=numbers.device), dim=0)
        half = levels // 2
        return self.project_out((((numbers[..., None] // basis) % levels) - half) / half)


class SkinModel(nn.Module):
    def __init__(self):
        super().__init__()
        self.embedder = PointEmbedding(phased=True)
        self.cond_encoder = ConditionEncoder()
        self.decoder = SkinDecoder()
        self.cond_quant = nn.Linear(WIDTH, LATENT)
        self.post_quant = nn.Linear(LATENT, WIDTH)
        self.FSQ = _Codes()

    def _features(self, cloud):
        return torch.cat((self.embedder(cloud[..., :3]), cloud[..., 3:]), dim=-1)

    def condition(self, cloud):
        """(points, 6) positions and normals to (1, COND_TOKENS, LATENT)."""
        queries = _spread(cloud, COND_TOKENS)
        return self.cond_quant(self.cond_encoder(self._features(queries)[None], self._features(cloud)[None]))

    def weights(self, codes, condition, cloud):
        """(bones, TOKENS_PER_BONE) code numbers to (points, bones) weights."""
        queries, out = self._features(cloud)[None], []
        for code in codes:
            z = self.post_quant(torch.cat((self.FSQ(code)[None], condition), dim=1))
            out.append(self.decoder(z, queries)[0, :, 0].float())
        return torch.stack(out, dim=1)


class _MeshAttention(nn.Module):
    def __init__(self, cross: bool):
        super().__init__()
        self.cross = cross
        if cross:
            self.c_q = nn.Linear(MESH_WIDTH, MESH_WIDTH, bias=False)
            self.c_kv = nn.Linear(MESH_WIDTH, MESH_WIDTH * 2, bias=False)
        else:
            self.c_qkv = nn.Linear(MESH_WIDTH, MESH_WIDTH * 3, bias=False)
        self.c_proj = nn.Linear(MESH_WIDTH, MESH_WIDTH)

    def forward(self, x, cloud=None):
        size = MESH_WIDTH // MESH_HEADS
        if self.cross:
            q = self.c_q(x).unflatten(-1, (MESH_HEADS, size))
            k, v = self.c_kv(cloud).unflatten(-1, (MESH_HEADS, size * 2)).split(size, dim=-1)
        else:
            q, k, v = self.c_qkv(x).unflatten(-1, (MESH_HEADS, size * 3)).split(size, dim=-1)
        return self.c_proj(_attention(q, k, v))


class _MeshMLP(nn.Module):
    def __init__(self):
        super().__init__()
        self.c_fc = nn.Linear(MESH_WIDTH, MESH_WIDTH * 4)
        self.c_proj = nn.Linear(MESH_WIDTH * 4, MESH_WIDTH)

    def forward(self, x):
        return self.c_proj(F.gelu(self.c_fc(x)))


class _MeshCross(nn.Module):
    def __init__(self):
        super().__init__()
        self.attn, self.mlp = _MeshAttention(True), _MeshMLP()
        self.ln_1, self.ln_2, self.ln_3 = (nn.LayerNorm(MESH_WIDTH) for _ in range(3))

    def forward(self, x, cloud):
        x = x + self.attn(self.ln_1(x), self.ln_2(cloud))
        return x + self.mlp(self.ln_3(x))


class _MeshSelf(nn.Module):
    def __init__(self):
        super().__init__()
        self.attn, self.mlp = _MeshAttention(False), _MeshMLP()
        self.ln_1, self.ln_2 = nn.LayerNorm(MESH_WIDTH), nn.LayerNorm(MESH_WIDTH)

    def forward(self, x):
        x = x + self.attn(self.ln_1(x))
        return x + self.mlp(self.ln_2(x))


class _MeshLayers(nn.Module):
    def __init__(self):
        super().__init__()
        self.resblocks = nn.ModuleList([_MeshSelf() for _ in range(8)])

    def forward(self, x):
        for block in self.resblocks:
            x = block(x)
        return x


class _MeshPoints(nn.Module):
    def __init__(self):
        super().__init__()
        self.fourier_embedder = PointEmbedding(phased=False)
        self.input_proj = nn.Linear(POINT_FEATURES, MESH_WIDTH)
        self.cross_attn = _MeshCross()
        self.self_attn = _MeshLayers()
        self.ln_post = nn.LayerNorm(MESH_WIDTH)

    def _project(self, cloud):
        return self.input_proj(torch.cat((self.fourier_embedder(cloud[..., :3]), cloud[..., 3:]), dim=-1))

    def forward(self, cloud):
        x = self.cross_attn(self._project(_spread(cloud, MESH_TOKENS))[None], self._project(cloud)[None])
        return self.ln_post(self.self_attn(x))


class MeshEncoder(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = _MeshPoints()

    def forward(self, cloud):
        return self.encoder(cloud)


class _Holder(nn.Module):
    def __init__(self):
        super().__init__()
        self.model = SkinModel()


def _program(parents) -> list:
    """What each position after the class token must hold: a fixed token, None for
    a free coordinate, or ("copy", position) for one written before.

    A joint is three coordinates and hangs on the joint before it; after BRANCH
    come six, the parent's and then its own.
    """
    out, places = [], []
    for joint, parent in enumerate(parents):
        if parent != joint - 1:
            out.append(BRANCH)
            out += [("copy", places[parent] + axis) for axis in range(3)]
        places.append(len(out))
        out += [None] * 3
    return [*out, EOS]


class TokenRig(nn.Module):
    def __init__(self):
        super().__init__()
        from transformers import Qwen3Config, Qwen3ForCausalLM
        self.vae = _Holder()
        self.mesh_encoder = MeshEncoder()
        self.output_proj = nn.Sequential(nn.Linear(MESH_WIDTH, LLM_WIDTH), nn.RMSNorm(LLM_WIDTH))
        self.transformer = Qwen3ForCausalLM(Qwen3Config(
            vocab_size=VOCAB, hidden_size=LLM_WIDTH, intermediate_size=3072, num_hidden_layers=28,
            num_attention_heads=16, num_key_value_heads=8, head_dim=128, max_position_embeddings=3192,
            rms_norm_eps=1e-6, rope_parameters={"rope_type": "default", "rope_theta": 1000000.0},
            tie_word_embeddings=True, attn_implementation="sdpa", bos_token_id=BOS, eos_token_id=STOP, pad_token_id=PAD))

    @classmethod
    def load(cls, path, device: str = "cpu") -> "TokenRig":
        state = torch.load(path, map_location="cpu", weights_only=True, mmap=True)["state_dict"]
        with torch.device("meta"):
            model = cls()
        # The skin encoder and the quantizer's way in are only used in training.
        unused = ("vae.model.encoder.", "vae.model.quant.", "vae.model.FSQ.project_in.")
        missing, extra = model.load_state_dict(
            {k: v for k, v in state.items() if not k.startswith(unused)}, strict=False, assign=True)
        if missing or extra:
            raise ValueError(f"{path} is not the skeleton model this version reads ({(missing or extra)[0]}).")
        # Buffers are not in the file: rebuild what the meta device left empty.
        model.vae.model.embedder = PointEmbedding(phased=True)
        model.mesh_encoder.encoder.fourier_embedder = PointEmbedding(phased=False)
        rotary = model.transformer.model.rotary_emb
        model.transformer.model.rotary_emb = type(rotary)(model.transformer.config)
        # The file is half precision in parts, which a processor cannot mix without autocast.
        return (model.float() if device == "cpu" else model.to(device)).eval()

    @torch.inference_mode()
    def rig(self, points, normals, parents, *, seed: int = 0, beams: int = 4,
            penalty: float = 2.0) -> tuple[np.ndarray, np.ndarray]:
        """Joint positions for the skeleton ``parents`` and a (points, bones)
        weight table, for a sampled mesh that fills [-1, 1], stands on Z and
        faces -Y."""
        from transformers import LogitsProcessor, LogitsProcessorList
        device = next(self.parameters()).device
        cloud = torch.from_numpy(np.concatenate((points, normals), axis=1).astype(np.float32)).to(device)
        program = _program(parents)
        length = len(program) + len(parents) * TOKENS_PER_BONE

        class Order(LogitsProcessor):
            def __call__(self, ids, scores):
                at = ids.shape[1]
                rule = program[at] if at < len(program) else None
                out = torch.full_like(scores, float("-inf"))
                if at >= length:
                    out[:, STOP] = 0
                elif at >= len(program):
                    out[:, SKELETON_VOCAB:STOP] = scores[:, SKELETON_VOCAB:STOP]
                elif rule is None:
                    out[:, :STEPS] = scores[:, :STEPS]
                elif isinstance(rule, tuple):
                    out.scatter_(1, ids[:, rule[1]:rule[1] + 1], 0)
                else:
                    out[:, rule] = 0
                return out

        torch.manual_seed(seed)
        # A processor without bfloat16 instructions emulates it many times slower than full precision.
        half = torch.float16 if device.type == "mps" else torch.bfloat16
        with torch.autocast(device.type, dtype=half, enabled=device.type != "cpu"):
            condition = self.vae.model.condition(cloud)
            start = self.transformer.get_input_embeddings()(torch.tensor([[BOS, MIXED]], device=device))
            embeds = torch.cat((self.output_proj(self.mesh_encoder(cloud)), start), dim=1).to(self.transformer.dtype)
            written = self.transformer.generate(
                inputs_embeds=embeds, attention_mask=torch.ones(embeds.shape[:2], dtype=torch.long, device=device),
                max_new_tokens=length + 1, do_sample=True, num_beams=beams, top_k=5, top_p=0.95, temperature=1.0,
                repetition_penalty=penalty, bos_token_id=BOS, eos_token_id=STOP, pad_token_id=PAD,
                logits_processor=LogitsProcessorList([Order()]))[0]
            free = [i for i, rule in enumerate(program) if rule is None]
            joints = (written[free].float().view(-1, 3) + 0.5) / STEPS * 2 - 1
            codes = written[len(program):length].view(-1, TOKENS_PER_BONE) - SKELETON_VOCAB
            weights = self.vae.model.weights(codes, condition, cloud)
        return joints.cpu().numpy(), weights.cpu().numpy()
