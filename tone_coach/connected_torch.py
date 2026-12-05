from __future__ import annotations

import os

import numpy as np

from .connected import N_CLASSES, Mlp


def cuda_available() -> bool:
    try:
        import torch
    except ImportError:
        return False
    return bool(torch.cuda.is_available())


def fit_mlp_torch(
    x: np.ndarray,
    y: np.ndarray,
    hidden: int = 64,
    l2: float = 1e-3,
    epochs: int = 30,
    lr: float = 3e-3,
    batch: int = 256,
    seed: int = 0,
    dropout: float = 0.0,
    device: str = "cuda",
    class_weight: np.ndarray | None = None,
) -> Mlp:
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    import torch
    import torch.nn.functional as F

    torch.use_deterministic_algorithms(True)
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    mean = x.mean(axis=0)
    std = x.std(axis=0) + 1e-6
    z = torch.as_tensor(((x - mean) / std).astype(np.float32), device=device)
    target = torch.as_tensor(np.asarray(y, dtype=np.int64), device=device)
    n, d = z.shape
    w1 = torch.tensor(rng.normal(0.0, 1.0 / np.sqrt(d), (d, hidden)), dtype=torch.float32, device=device, requires_grad=True)
    b1 = torch.zeros(hidden, device=device, requires_grad=True)
    w2 = torch.tensor(
        rng.normal(0.0, 1.0 / np.sqrt(hidden), (hidden, N_CLASSES)), dtype=torch.float32, device=device, requires_grad=True
    )
    b2 = torch.zeros(N_CLASSES, device=device, requires_grad=True)
    weight = torch.as_tensor(class_weight, dtype=torch.float32, device=device) if class_weight is not None else None
    opt = torch.optim.Adam([{"params": [w1, w2], "weight_decay": l2}, {"params": [b1, b2], "weight_decay": 0.0}], lr=lr)
    gen = torch.Generator(device=device).manual_seed(seed)
    for _ in range(epochs):
        order = torch.randperm(n, generator=gen, device=device)
        for lo in range(0, n, batch):
            idx = order[lo : lo + batch]
            h = torch.tanh(z[idx] @ w1 + b1)
            if dropout > 0.0:
                keep = (torch.rand(h.shape, generator=gen, device=device) > dropout).float() / (1.0 - dropout)
                h = h * keep
            loss = F.cross_entropy(h @ w2 + b2, target[idx], weight=weight)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
    params = [p.detach().double().cpu().numpy() for p in (w1, b1, w2, b2)]
    return Mlp(mean=mean, std=std, w1=params[0], b1=params[1], w2=params[2], b2=params[3])
