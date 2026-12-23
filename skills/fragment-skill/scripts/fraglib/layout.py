"""3D positions for the graph page: a multilevel force-directed layout in numpy.

Linked nodes pull each other together and all nodes push each other apart. Three things
keep that affordable for a million nodes:

- The graph is shrunk level by level (every node merges with its strongest neighbour).
  The small graph is laid out first, and each larger one starts from that result, so it
  only needs a few steps.
- Repulsion is computed on a grid: count the nodes per cell, convolve with the force
  field by FFT, read the force back per node. The cost does not depend on who is near whom.
- Everything is a whole-array operation. There is no Python loop over nodes or links.

The result is the same on every run for the same input and numpy version.
"""

from __future__ import annotations

import numpy as np

SEED = 2011
# A weak push and a strong pull keep linked groups compact, with visible gaps between them.
GRAVITY = 0.3
PUSH = 0.07
PULL = 0.7
GAP = 0.45              # closest that two dots should be, in units of the average distance
NEIGHBORS = 6
COARSEST = 64           # stop shrinking here
MAX_LEVELS = 24
EXACT = 600             # up to this many nodes, compute repulsion pair by pair


def _merge_level(n: int, a, b, w, mass, rng) -> tuple[np.ndarray, int]:
    """Give every node the number of its cluster in the next smaller graph."""
    # Prefer strong links between light nodes, else everything collapses into the hubs.
    # The random factor breaks ties, and it has to be the same seen from both ends.
    score = w / np.sqrt(mass[a] * mass[b]) * (1 + 0.1 * rng.random(len(a), dtype=np.float32))
    rank = np.empty(len(a), dtype=np.int64)
    rank[np.argsort(score, kind="stable")] = np.arange(len(a))
    best = np.full(n, -1, dtype=np.int64)
    np.maximum.at(best, a, rank)
    np.maximum.at(best, b, rank)
    edge_at = np.empty(len(a), dtype=np.int64)
    edge_at[rank] = np.arange(len(a))
    parent = np.arange(n)
    has = best >= 0
    e = edge_at[best[has]]
    me = parent[has]
    parent[has] = a[e] + b[e] - me                      # the other end of the best link
    # Best links form trees whose top two nodes point at each other. Cut that loop, then
    # let everybody point at the top.
    ids = np.arange(n)
    parent = np.where((parent[parent] == ids) & (ids < parent), ids, parent)
    while True:
        up = parent[parent]
        if np.array_equal(up, parent):
            break
        parent = up
    tops, cluster = np.unique(parent, return_inverse=True)
    return cluster, len(tops)


def _combine(n: int, a, b, w):
    """Sum parallel links and drop loops."""
    lo, hi = np.minimum(a, b).astype(np.int64), np.maximum(a, b).astype(np.int64)
    keep = lo != hi
    key, inverse = np.unique(lo[keep] * n + hi[keep], return_inverse=True)
    return key // n, key % n, np.bincount(inverse, weights=w[keep], minlength=len(key)).astype(np.float32)


class _Field:
    """Repulsion from all nodes at once, on a grid."""

    def __init__(self, cells: int):
        self.g = g = cells
        axis = np.fft.fftfreq(g, 1 / g).astype(np.float32)
        x, y, z = np.meshgrid(axis, axis, axis, indexing="ij", sparse=True)
        self.kernel = np.fft.rfftn(1 / np.sqrt(x * x + y * y + z * z + 0.6)).astype(np.complex64)

    def push(self, pos, mass, rng) -> np.ndarray:
        """Force per unit of mass, in units where a point mass gives ``mass / distance²``."""
        g = self.g
        centre = pos.mean(axis=0)
        # Half the grid stays empty: the FFT is periodic, so the far side would push back.
        half = float(np.abs(pos - centre).max()) * 2.1 + 1e-6
        cell = 2 * half / g
        # A new random offset per step averages the cell borders out.
        at = (pos - centre + half) / cell + rng.random(3, dtype=np.float32)
        low = np.floor(at).astype(np.int64)
        frac = (at - low).astype(np.float32)
        low = np.clip(low, 1, g - 3)
        flat = (low[:, 0] * g + low[:, 1]) * g + low[:, 2]
        corners = []
        for i in (0, 1):
            for j in (0, 1):
                for k in (0, 1):
                    share = ((frac[:, 0] if i else 1 - frac[:, 0]) * (frac[:, 1] if j else 1 - frac[:, 1])
                             * (frac[:, 2] if k else 1 - frac[:, 2]))
                    corners.append((flat + (i * g + j) * g + k, share))
        grid = np.zeros(g ** 3, dtype=np.float32)
        for where, share in corners:
            grid += np.bincount(where, weights=share * mass, minlength=g ** 3).astype(np.float32)
        spectrum = np.fft.rfftn(grid.reshape(g, g, g)) * self.kernel
        potential = np.fft.irfftn(spectrum, s=(g, g, g), axes=(0, 1, 2)).astype(np.float32)
        force = np.empty_like(pos)
        for axis in range(3):
            slope = ((np.roll(potential, 1, axis) - np.roll(potential, -1, axis)) / 2).ravel()
            total = np.zeros(len(pos), dtype=np.float32)
            for where, share in corners:
                total += slope[where] * share
            force[:, axis] = total
        return force / cell ** 2


def _push_exact(pos, mass) -> np.ndarray:
    """The same force from every pair. A grid is too coarse to keep a few nodes apart."""
    gap = pos[:, None, :] - pos[None, :, :]
    square = (gap * gap).sum(axis=2) + 0.05
    return (gap * (mass[None, :] / (square * np.sqrt(square)))[:, :, None]).sum(axis=1)


def _keep_apart(pos, gap: float, rng, rounds: int) -> np.ndarray:
    """Move nodes that are closer than ``gap`` away from each other.

    The grid cannot see what happens inside one of its cells, so a tightly linked group
    would end up on one spot. Sorting by small cells puts close nodes next to each other,
    and comparing each node with the next few in that order finds most of the overlaps.
    """
    pos = pos.astype(np.float32)
    for _ in range(rounds):
        cell = np.floor(pos / gap + rng.random(3, dtype=np.float32)).astype(np.int64)
        cell -= cell.min(axis=0)
        wide = cell.max(axis=0) + 1
        order = np.argsort((cell[:, 0] * wide[1] + cell[:, 1]) * wide[2] + cell[:, 2], kind="stable")
        now = pos[order]
        for k in range(1, min(NEIGHBORS, len(pos) - 1) + 1):
            apart = now[k:] - now[:-k]
            distance = np.sqrt((apart * apart).sum(axis=1))
            close = np.flatnonzero(distance < gap)
            if not len(close):
                continue
            # Nodes on the very same spot leave in random directions.
            away = apart[close] + (rng.random((len(close), 3), dtype=np.float32) - 0.5) * (0.1 * gap)
            away *= (0.35 * (gap - distance[close]) / np.sqrt((away * away).sum(axis=1) + 1e-12))[:, None]
            now[close + k] += away
            now[close] -= away
        pos[order] = now
    return pos


def _relax(pos, a, b, w, mass, steps: int, heat: float, rng) -> np.ndarray:
    n = len(pos)
    field = None if n <= EXACT else _Field(int(np.clip(2 * round(n ** (1 / 3)), 24, 128)))
    degree = (np.bincount(a, weights=w, minlength=n) + np.bincount(b, weights=w, minlength=n)).astype(np.float32)
    # A hub is pulled by all its links at once. Without this it would overshoot.
    calm = 1 / np.maximum(degree, 1)
    for step in range(steps):
        force = field.push(pos, mass, rng) if field else _push_exact(pos, mass)
        force -= (pos - pos.mean(axis=0)) * GRAVITY
        move = force * PUSH
        if len(a):
            gap = pos[b] - pos[a]
            pull = gap * w[:, None]
            for axis in range(3):
                net = np.bincount(a, weights=pull[:, axis], minlength=n) - np.bincount(b, weights=pull[:, axis], minlength=n)
                move[:, axis] += net.astype(np.float32) * calm * PULL
        length = np.sqrt((move * move).sum(axis=1)) + 1e-9
        limit = heat * (1 - step / steps) + 0.02 * heat
        pos = pos + move * np.minimum(1, limit / length)[:, None]
    return pos


def layout(n: int, a, b, w=None, progress=None) -> np.ndarray:
    """Positions (n × 3, float32) for ``n`` nodes and the links ``a[i]`` - ``b[i]``."""
    rng = np.random.default_rng(SEED)
    a, b = np.asarray(a, dtype=np.int64), np.asarray(b, dtype=np.int64)
    w = np.ones(len(a), dtype=np.float32) if w is None else np.asarray(w, dtype=np.float32)
    if n == 0:
        return np.zeros((0, 3), dtype=np.float32)
    a, b, w = _combine(n, a, b, w)
    mass = np.ones(n, dtype=np.float32)
    levels, clusters = [(n, a, b, w, mass)], []
    while n > COARSEST and len(a) and len(levels) < MAX_LEVELS:
        cluster, smaller = _merge_level(n, a, b, w, mass, rng)
        if smaller > 0.95 * n:
            break
        clusters.append(cluster)
        a, b, w = _combine(smaller, cluster[a], cluster[b], w)
        mass = np.bincount(cluster, weights=mass, minlength=smaller).astype(np.float32)
        n = smaller
        levels.append((n, a, b, w, mass))

    size = float(levels[0][0]) ** (1 / 3)               # edge of a cube with one node per unit
    pos = (rng.random((n, 3), dtype=np.float32) - 0.5) * size
    for depth in range(len(levels) - 1, -1, -1):
        n, a, b, w, mass = levels[depth]
        first = depth == len(levels) - 1
        if not first:
            spread = np.cbrt(levels[depth + 1][4])[clusters[depth]][:, None]
            pos = pos[clusters[depth]] + (rng.random((n, 3), dtype=np.float32) - 0.5) * spread
        steps = 150 if first and n < 20_000 else 60 if n < 50_000 else 40 if n < 300_000 else 24
        pos = _relax(pos, a, b, w, mass, steps, size * (0.1 if first else 0.04 * (n / levels[0][0]) ** (-1 / 6)), rng)
        if progress:
            progress(depth, len(levels), n)
    return _keep_apart(pos, GAP, rng, 30 if n < 300_000 else 14) if n > 1 else pos


def quantize(pos: np.ndarray) -> np.ndarray:
    """Fit positions into a cube of 16-bit whole numbers. Far outliers are pulled in."""
    if not len(pos):
        return np.zeros((0, 3), dtype=np.uint16)
    pos = pos - np.median(pos, axis=0)
    radius = np.sqrt((pos * pos).sum(axis=1))
    reach = float(np.quantile(radius, 0.999)) * 1.15 + 1e-6
    pos = pos * np.minimum(1, reach / np.maximum(radius, 1e-9))[:, None]
    return np.round((pos / reach * 0.5 + 0.5) * 65535).astype(np.uint16)
