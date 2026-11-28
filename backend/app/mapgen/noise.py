from __future__ import annotations

import numpy as np


def _fade(t: np.ndarray) -> np.ndarray:
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def value_noise_2d(
    x: np.ndarray,
    y: np.ndarray,
    grid_w: int,
    grid_h: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Fast vectorized deterministic 2D smooth value noise in [0, 1]."""
    grid = rng.random((grid_h + 2, grid_w + 2), dtype=np.float64)
    gx = np.clip(x * grid_w, 0.0, grid_w - 1e-6)
    gy = np.clip(y * grid_h, 0.0, grid_h - 1e-6)

    x0 = np.floor(gx).astype(np.int32)
    y0 = np.floor(gy).astype(np.int32)
    tx = _fade(gx - x0)
    ty = _fade(gy - y0)

    v00 = grid[y0, x0]
    v10 = grid[y0, x0 + 1]
    v01 = grid[y0 + 1, x0]
    v11 = grid[y0 + 1, x0 + 1]

    nx0 = v00 * (1.0 - tx) + v10 * tx
    nx1 = v01 * (1.0 - tx) + v11 * tx
    return nx0 * (1.0 - ty) + nx1 * ty


def fbm_2d(
    nx: np.ndarray,
    ny: np.ndarray,
    rng: np.random.Generator,
    octaves: int = 4,
    base_freq: int = 4,
    persistence: float = 0.5,
) -> np.ndarray:
    """Multi-octave fractal Brownian motion normalized to [-1, 1]."""
    total = np.zeros_like(nx, dtype=np.float64)
    amp = 1.0
    amp_sum = 0.0
    freq = base_freq
    for _ in range(octaves):
        n = value_noise_2d(nx, ny, freq, max(2, int(freq * 0.65)), rng)
        total += (n * 2.0 - 1.0) * amp
        amp_sum += amp
        amp *= persistence
        freq *= 2
    return total / max(amp_sum, 1e-9)
