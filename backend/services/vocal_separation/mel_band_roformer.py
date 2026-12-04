# Mel-Band RoFormer, inference only.
#
# Adapted from lucidrains/BS-RoFormer (https://github.com/lucidrains/BS-RoFormer),
# MIT License, Copyright (c) 2023 Phil Wang:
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
# Rewritten in plain torch (no einops, beartype or rotary-embedding package) and
# cut to the layout of the published vocal model (time and frequency
# transformers per layer, rotary attention with per-head gates, no residual
# streams); module names follow the original so its weights load unchanged.
"""Mel-Band RoFormer source separation network (Wang et al., arXiv:2310.01809)."""
from __future__ import annotations

import torch
import torch.nn.functional as F
from torch import nn


class RMSNorm(nn.Module):
    def __init__(self, dim: int):
        super().__init__()
        self.scale = dim ** 0.5
        self.gamma = nn.Parameter(torch.ones(dim))

    def forward(self, x):
        return F.normalize(x, dim=-1) * self.scale * self.gamma


class RotaryEmbedding(nn.Module):
    """Rotary position embedding on interleaved channel pairs."""

    def __init__(self, dim: int, theta: float = 10000.0):
        super().__init__()
        freqs = 1.0 / (theta ** (torch.arange(0, dim, 2)[: dim // 2].float() / dim))
        self.freqs = nn.Parameter(freqs, requires_grad=False)

    def rotate(self, t):
        pos = torch.arange(t.shape[-2], device=t.device, dtype=self.freqs.dtype)
        angles = (pos[:, None] * self.freqs[None, :]).repeat_interleave(2, dim=-1)
        pairs = t.unflatten(-1, (-1, 2))
        rotated = torch.stack((-pairs[..., 1], pairs[..., 0]), dim=-1).flatten(-2)
        return t * angles.cos().to(t.dtype) + rotated * angles.sin().to(t.dtype)


class FeedForward(nn.Module):
    def __init__(self, dim: int, mult: int = 4, dropout: float = 0.0):
        super().__init__()
        inner = int(dim * mult)
        self.net = nn.Sequential(
            RMSNorm(dim), nn.Linear(dim, inner), nn.GELU(), nn.Dropout(dropout),
            nn.Linear(inner, dim), nn.Dropout(dropout),
        )

    def forward(self, x):
        return self.net(x)


class Attention(nn.Module):
    def __init__(self, dim: int, heads: int, dim_head: int, rotary_embed: RotaryEmbedding, dropout: float = 0.0):
        super().__init__()
        self.heads = heads
        self.rotary_embed = rotary_embed
        self.norm = RMSNorm(dim)
        self.to_qkv = nn.Linear(dim, heads * dim_head * 3, bias=False)
        self.to_gates = nn.Linear(dim, heads)
        self.to_out = nn.Sequential(nn.Linear(heads * dim_head, dim, bias=False), nn.Dropout(dropout))

    def forward(self, x):
        x = self.norm(x)
        b, n, _ = x.shape
        q, k, v = self.to_qkv(x).view(b, n, 3, self.heads, -1).permute(2, 0, 3, 1, 4)
        q, k = self.rotary_embed.rotate(q), self.rotary_embed.rotate(k)
        out = F.scaled_dot_product_attention(q, k, v)
        out = out * self.to_gates(x).permute(0, 2, 1).unsqueeze(-1).sigmoid()
        return self.to_out(out.transpose(1, 2).reshape(b, n, -1))


class Transformer(nn.Module):
    def __init__(self, dim: int, depth: int, heads: int, dim_head: int, rotary_embed: RotaryEmbedding,
                 attn_dropout: float = 0.0, ff_dropout: float = 0.0):
        super().__init__()
        self.layers = nn.ModuleList([
            nn.ModuleList([
                Attention(dim, heads, dim_head, rotary_embed, attn_dropout),
                FeedForward(dim, dropout=ff_dropout),
            ])
            for _ in range(depth)
        ])
        self.norm = RMSNorm(dim)

    def forward(self, x):
        for attn, ff in self.layers:
            x = attn(x) + x
            x = ff(x) + x
        return self.norm(x)


class BandSplit(nn.Module):
    def __init__(self, dim: int, dim_inputs: tuple):
        super().__init__()
        self.dim_inputs = dim_inputs
        self.to_features = nn.ModuleList([nn.Sequential(RMSNorm(d), nn.Linear(d, dim)) for d in dim_inputs])

    def forward(self, x):
        parts = x.split(self.dim_inputs, dim=-1)
        return torch.stack([net(p) for p, net in zip(parts, self.to_features)], dim=-2)


def _mlp(dim_in: int, dim_out: int, dim_hidden: int, depth: int) -> nn.Sequential:
    dims = (dim_in, *((dim_hidden,) * depth), dim_out)
    layers = []
    for i, (a, b) in enumerate(zip(dims[:-1], dims[1:])):
        layers.append(nn.Linear(a, b))
        if i < len(dims) - 2:
            layers.append(nn.Tanh())
    return nn.Sequential(*layers)


class MaskEstimator(nn.Module):
    def __init__(self, dim: int, dim_inputs: tuple, depth: int, mlp_expansion_factor: int = 4):
        super().__init__()
        self.to_freqs = nn.ModuleList([
            nn.Sequential(_mlp(dim, d * 2, dim * mlp_expansion_factor, depth), nn.GLU(dim=-1))
            for d in dim_inputs
        ])

    def forward(self, x):
        return torch.cat([mlp(band) for band, mlp in zip(x.unbind(dim=-2), self.to_freqs)], dim=-1)


class MelBandRoformer(nn.Module):
    def __init__(self, dim: int, *, depth: int, stereo: bool = True, num_stems: int = 1,
                 time_transformer_depth: int = 1, freq_transformer_depth: int = 1, num_bands: int = 60,
                 dim_head: int = 64, heads: int = 8, sample_rate: int = 44100, stft_n_fft: int = 2048,
                 stft_hop_length: int = 441, stft_win_length: int = 2048, mask_estimator_depth: int = 2):
        super().__init__()
        from librosa import filters

        self.audio_channels = 2 if stereo else 1
        time_rotary = RotaryEmbedding(dim_head)
        freq_rotary = RotaryEmbedding(dim_head)
        self.layers = nn.ModuleList([
            nn.ModuleList([
                Transformer(dim, time_transformer_depth, heads, dim_head, time_rotary),
                Transformer(dim, freq_transformer_depth, heads, dim_head, freq_rotary),
            ])
            for _ in range(depth)
        ])
        self.stft_kwargs = dict(n_fft=stft_n_fft, hop_length=stft_hop_length, win_length=stft_win_length,
                                normalized=False)
        self.win_length = stft_win_length

        freqs = stft_n_fft // 2 + 1
        bank = torch.from_numpy(filters.mel(sr=sample_rate, n_fft=stft_n_fft, n_mels=num_bands))
        bank[0, 0] = bank[0, 1] * 0.25
        bank[-1, -1] = bank[-1, -2] * 0.25
        freqs_per_band = bank > 0
        if not freqs_per_band.any(dim=0).all():
            raise ValueError("every frequency must fall in at least one mel band")
        freq_indices = torch.arange(freqs).expand(num_bands, freqs)[freqs_per_band]
        if stereo:
            freq_indices = (freq_indices[:, None] * 2 + torch.arange(2)).reshape(-1)
        self.register_buffer("freq_indices", freq_indices, persistent=False)
        self.register_buffer("num_bands_per_freq", freqs_per_band.sum(dim=0), persistent=False)
        per_band = tuple(2 * int(f) * self.audio_channels for f in freqs_per_band.sum(dim=1).tolist())
        self.band_split = BandSplit(dim, per_band)
        self.mask_estimators = nn.ModuleList([MaskEstimator(dim, per_band, mask_estimator_depth)
                                              for _ in range(num_stems)])

    def forward(self, audio):
        """(batch, channels, samples) in, (batch, channels, samples') of the first stem out."""
        b, s, t = audio.shape
        window = torch.hann_window(self.win_length, device=audio.device)
        spec = torch.stft(audio.reshape(b * s, t), **self.stft_kwargs, window=window, return_complex=True)
        f, frames = spec.shape[-2:]
        spec = torch.view_as_real(spec).reshape(b, s, f, frames, 2).permute(0, 2, 1, 3, 4).reshape(b, f * s, frames, 2)

        x = spec[:, self.freq_indices].permute(0, 2, 1, 3).reshape(b, frames, -1)
        x = self.band_split(x)  # b, t, bands, d
        for time_tf, freq_tf in self.layers:
            bands, d = x.shape[2], x.shape[3]
            x = x.permute(0, 2, 1, 3).reshape(b * bands, frames, d)
            x = time_tf(x).reshape(b, bands, frames, d).permute(0, 2, 1, 3)
            x = freq_tf(x.reshape(b * frames, bands, d)).reshape(b, frames, bands, d)

        n = len(self.mask_estimators)
        masks = torch.stack([est(x) for est in self.mask_estimators], dim=1)  # b, n, t, (f' c)
        masks = masks.reshape(b, n, frames, -1, 2).permute(0, 1, 3, 2, 4).contiguous()
        masks = torch.view_as_complex(masks.float())
        spec_c = torch.view_as_complex(spec.contiguous()).unsqueeze(1).expand(b, n, f * s, frames)
        index = self.freq_indices.view(1, 1, -1, 1).expand(b, n, -1, frames)
        summed = torch.zeros_like(spec_c).scatter_add_(2, index, masks.to(spec_c.dtype))
        denom = self.num_bands_per_freq.repeat_interleave(s).view(-1, 1).clamp(min=1e-8)
        spec_c = spec_c * (summed / denom)
        spec_c = spec_c.reshape(b, n, f, s, frames).permute(0, 1, 3, 2, 4).reshape(b * n * s, f, frames)
        out = torch.istft(spec_c, **self.stft_kwargs, window=window, return_complex=False)
        return out.reshape(b, n, s, -1)[:, 0]
