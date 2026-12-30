"""Three sizes (LOD0, LOD1, LOD2) of a map piece, from what master.py left. In Blender, headless.

    blender -b --factory-startup --python-exit-code 1 --python tools/sizes.py -- OUT \\
        --name station_bench --materials DIR --lods lods.json [--moving moving.json]

tools/order.py runs this when an order brings `lods`: [{"level": 0, "limit": 2500, "screenHeight": 0.3}, ...]
(references/orders.md). LOD0 is the master, triangle for triangle. LOD1 is its `main` and `part`, LOD2 its
`main` alone, and each of them is made lighter until its limit is met:

- It starts from OUT/whole.npz, the pieces as master.py collapsed them but with the triangles that were
  hidden still there: what covered them may be gone at this size.
- For each loose piece it works out how far its surface moves with fewer and fewer triangles: collapsed, as
  its hull, as one closed box, or left out (then the distance is to the pieces beside it). Pieces that lie
  together may also become one box. No card with a picture ever stands in for a shape.
- One distance then holds for the whole model: the smallest one that meets the limit.
- That distance may not be more than MOST pixels where Unity first shows the size. When the limit asks for
  more, the size keeps its shape, stays over its limit, and says so.
- LOD1 is also seen by one who stands on the model (`nearness`): it stays within CLOSE where its limit
  allows it, what is walked on first. Only when LOOSE is not enough is it made as if from afar.
- A size still over its limit becomes one box, when all of it looks like one (`whole_box`).
- Closed shapes that look inward are counted (`inside_out`): Unity draws no back faces, nor do the pictures.

Parts that move (`moving` of the order) are meshes of their own, one a group and size, and in every size whatever
their level is. Nothing goes across two groups: no shape stands for pieces of both, none is left out because it lies
near the other, and none is hidden by it. The limit, the one distance and the pictures are for all of them together.
No mesh is heavier than its own one at the size before. A size starts from solids with their hidden sides, which LOD0
does without, so with room under the limit a group could be: then it keeps the triangles of the size before.
All points stay in the model's axes. An order with `moving` and no `lods` comes here too: then only the meshes of the
groups are made, of the master as it is, and there are no pictures.

Writes OUT/<name>_sizes.glb (meshes SM_<Name>_LOD0.. and SM_<Name>__<group>_LOD0.. with the master's own materials)
for the game export, OUT/review/lod<N>.jpg (one camera for all) and lod<N>_far.jpg (as large as Unity shows it);
prints one JSON line, or `FAILED <reason>`, exit 1.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import struct
import sys
import time
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from game_textures import read_glb                                         # noqa: E402
from master import (GAP, HIGH, WIDE, Collapse, Draft, camel, cells, dress, flat_faces, group_of, hidden_apart, join, lab,   # noqa: E402
                    local, loose, read_moving, samples, solid, srgb, stage, views, volume, weld)

KEPT = (("main", "part", "detail"), ("main", "part"), ("main",))            # the part levels of each size
SCREEN = 1080              # the picture height the pixels below are of
FREE, MOST = 0.5, 8        # pixels a surface may move: always, and at most to meet a limit
SHOWN = (0.3, 0.1)         # Unity goes to the next size below this share of the screen height, when the order does not say
CLOSE, LOOSE = 0.003, 0.15     # metres LOD1 may be off, always and at most to meet its limit: on Low the player stands on it.
                           # When that is not enough, FREE and MOST hold for it too
NEAR = {"walked": 4, "eye": 2}      # there a distance counts as so many times as large
FULL = 0.98                # of what one box around the whole hides must be hidden by the model too
LEVEL = 0.001              # metres the top of a thing to walk on may go up or down
PATCH = 3                  # a colour that goes counts as its patch's half width over this
FEWEST = 8                 # triangles of a collapsed closed piece: below that a box is the better shape


class Body:
    """Triangles with what `dress` and `hidden` read of a Draft. `group`: that of each part; G: of each triangle."""

    def __init__(self, P, N, U, M, K, parts, names, group):
        self.P, self.N, self.U, self.M, self.K, self.parts, self.names = P, N, U, M.astype(int), K.astype(int), parts, names
        self.M2, self.group, self.G = self.M, group, group[self.K]
        Draft.normals(self)

    def other(self, a: int, b: int) -> float:
        """0 for the same colour, 1 for one that stands out or is not known."""
        x, y = (self.look.get(self.names[m]) for m in (a, b))
        return 0.0 if a == b else 1.0 if x is None or y is None else min(1.0, float(np.linalg.norm(x - y)) / 30)

    def only(self, keep: np.ndarray) -> "Body":
        return Body(*(a[keep] for a in (self.P, self.N, self.U, self.M, self.K)), self.parts, self.names, self.group)


def kept(parts: list[tuple[str, str]], group: np.ndarray, level: int) -> np.ndarray:
    """True for each part the size has: all that moves, and of the rest those of the size's levels. When the model's
    `main` parts all move, what stands still keeps its next best, or they would move in the air."""
    tags, still = KEPT[level], {l for (_, l), g in zip(parts, group) if not g}
    if group.any() and still and not still & set(tags):
        tags = ("part",) if "part" in still else tuple(still)
    return np.array([bool(g) or l in tags for (_, l), g in zip(parts, group)])


def apart(f: np.ndarray) -> np.ndarray:
    """The shape of each triangle: like `loose`, but two that only touch at a corner or along an edge are two."""
    a, b = f.ravel(), np.roll(f, -1, axis=1).ravel()
    edge, uses = np.unique(np.minimum(a, b) * (f.max() + 1) + np.maximum(a, b), return_inverse=True, return_counts=True)[1:]
    edge = edge.ravel()
    return loose(np.where(uses[edge] == 2, edge, len(uses) + np.arange(len(edge))).reshape(-1, 3))


def groups(d: Body, close: bool = False) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """(triangles, vertices, faces) of every loose piece, per part and material. `close`: solids that touch are
    pieces of their own, so that each keeps its shape."""
    out = []
    for k, m in np.unique(np.stack([d.K, d.M], 1), axis=0).tolist():
        ids = np.flatnonzero((d.K == k) & (d.M == m) & (d.area > 1e-12))
        if not len(ids):
            continue
        f = weld(d.P[ids].reshape(-1, 3)).reshape(-1, 3)
        ok = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])
        ids, f = ids[ok], f[ok]
        if not len(ids):
            continue
        piece = loose(f)
        for j in range(piece.max() + 1 if close else 0):
            i = np.flatnonzero(piece == j)
            if (k := apart(f[i])).any() and all(solid(d.P[ids[i[k == x]]], f[i[k == x]]) for x in range(k.max() + 1)):
                piece[i] = np.where(k > 0, piece.max() + k, j)
        for j in range(piece.max() + 1):
            i, g = ids[piece == j], f[piece == j]
            used, g = np.unique(g, return_inverse=True)
            v = np.zeros((len(used), 3))
            v[g.ravel()] = d.P[i].reshape(-1, 3)
            out.append((i, v, g.reshape(-1, 3)))
    return out


def tree(p: np.ndarray) -> BVHTree:
    return BVHTree.FromPolygons(p.reshape(-1, 3).tolist(), np.arange(len(p) * 3).reshape(-1, 3).tolist())


def away(points: np.ndarray, t: BVHTree, limit: float = math.inf) -> float:
    """The largest distance of the points to the triangles; inf when it is over the limit."""
    most, near = 0.0, t.find_nearest
    for k in range(7):                                      # a far one shows up soon
        for q in points[k::7].tolist():
            x = near(q)[3]
            most = max(most, math.inf if x is None else x)
        if most > limit:
            return math.inf
    return most


def net(p: np.ndarray, size: float, most: int = 4) -> np.ndarray:
    return samples(p, max(0.01, size / 24), most)


def hull(v: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """The convex hull, closed and facing outward; None for a flat piece."""
    lo, hi = v.min(0), v.max(0)
    bm = bmesh.new()
    try:
        for p in np.unique(np.round(v, 6), axis=0).tolist():
            bm.verts.new(p)
        got = bmesh.ops.convex_hull(bm, input=bm.verts[:], use_existing_faces=False)
        bmesh.ops.delete(bm, geom=[x for x in {*got["geom_interior"], *got["geom_unused"]} if isinstance(x, bmesh.types.BMVert)], context="VERTS")
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bm.verts.index_update()
        if len(bm.faces) < 4:
            return None
        w = np.array([x.co[:] for x in bm.verts])
        f = np.array([[x.index for x in g.verts] for g in bm.faces], int)
    finally:
        bm.free()
    full = volume(w[f])
    if abs(full) < 1e-3 * float(np.prod(np.maximum(hi - lo, 1e-4))) or abs(full) < 1e-10:
        return None
    return w, f if full > 0 else f[:, ::-1]


QUADS = np.array([[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]])      # seen from outside, against the clock
BOX = np.concatenate([QUADS[:, [0, 1, 2]], QUADS[:, [0, 2, 3]]], 1).reshape(-1, 3)      # two triangles after each other are a side


def box(p: np.ndarray, area: np.ndarray, n: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The closed box around the points that takes the least room: (corners, axes, sizes). Its axes are the
    normals of the largest faces, or the way the piece is long."""
    q = p - p.mean(0)
    way = np.linalg.eigh(q.T @ q)[1].T[::-1]
    n = np.where(np.abs(n @ (1, 2, 4))[:, None] < 1e-9, n, n * np.sign(n @ (1, 2, 4))[:, None])      # a side and the one behind it as one
    near, of = np.unique(np.round(n, 2), axis=0, return_inverse=True)
    main = near[np.argsort(-np.bincount(of.ravel(), area), kind="stable")[:8]]
    main = np.concatenate([main / np.maximum(np.linalg.norm(main, axis=1, keepdims=True), 1e-9), way[:1], [[0, 0, 1.0]]])
    a = np.repeat(main, len(main) + 2, axis=0)
    b = np.tile(np.concatenate([main, way[1:2], [[1.0, 0, 0]]]), (len(main), 1))
    b = b - a * (a * b).sum(1, keepdims=True)
    size = np.linalg.norm(b, axis=1)
    a, b = a[size > 0.2], b[size > 0.2] / size[size > 0.2][:, None]
    r = np.stack([a, b, np.cross(a, b)], 1)
    across = q @ r.reshape(-1, 3).T
    lo, hi = across.min(0).reshape(-1, 3), across.max(0).reshape(-1, 3)
    room = np.maximum(hi - lo, 1e-3).prod(1)
    k = int(np.argmax(room <= room.min() * 1.001))
    r, lo, hi = r[k], lo[k], hi[k]
    thin = np.maximum(0.001 - (hi - lo), 0) / 2             # a sheet: a box all the same
    return corners(lo - thin, hi + thin, r, p.mean(0)), r, hi - lo


def corners(lo, hi, r, at) -> np.ndarray:
    c = np.array([[(lo, hi)[i >> 2 & 1][0], (lo, hi)[i >> 1 & 1][1], (lo, hi)[i & 1][2]] for i in range(8)])
    return c @ r + at


def crisp(v: np.ndarray, n: np.ndarray, area: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    """For a solid that is as full as its hull: what fewer and fewer of its sides enclose, the one whose place sticks
    out least without it going first. So a broken edge goes and every other side stays where it is, which collapsing
    does not promise."""
    side, of = np.unique(np.round(np.column_stack([n, (n * v[:, 0]).sum(1)]), 3), axis=0, return_inverse=True)
    side = side[np.argsort(-np.bincount(of.ravel(), area), kind="stable")[:16]]
    p = v.reshape(-1, 3)
    mid, far = (p.min(0) + p.max(0)) / 2, 2 * float(np.linalg.norm(np.ptp(p, axis=0)))
    way = np.concatenate([np.eye(3), -np.eye(3)])
    side = np.concatenate([side, np.column_stack([way, way @ mid + far])])      # these six: a side too few would leave it open
    here = np.ones(len(side), bool)
    three = np.array(list(itertools.combinations(range(len(side)), 3)))
    m = side[three][:, :, :3]
    ok = np.abs(np.linalg.det(m)) > 1e-3
    three = three[ok]
    p = np.linalg.solve(m[ok], side[three][:, :, 3:])[..., 0]          # where three sides meet
    out = p @ side[:, :3].T - side[:, 3]                    # how far that is past each side
    past, of = out > 1e-4, np.zeros(out.shape, bool)
    of[np.arange(len(p))[:, None], three] = True
    got = []
    while here.sum() > 4 + 6:
        gone = (past & here).sum(1)
        open_ = (of & ~here).any(1)
        cost = [max(out[(gone == 1) & past[:, k] & ~open_, k], default=0) for k in range(len(side) - 6) if here[k]]
        k = np.flatnonzero(here)[int(np.argmin(cost))]
        if min(cost) > far / 4:
            break
        here[k] = False
        w = p[~(past & here).any(1) & (of <= here).all(1)]
        if len(w) < 4 or np.abs(w - mid).max() > far * 0.9:
            break
        if h := hull(np.unique(np.round(w, 5), axis=0)):
            got.append(flat_faces(*h))
    return got


class Piece:
    """A loose piece and the ways to draw it: `ways` is [(triangles, how far the surface moves, vertices, faces, is a box)],
    each one lighter and further off than the one before."""

    def __init__(self, d: Body, ids: np.ndarray, v: np.ndarray, f: np.ndarray, collapse: Collapse, fixed: bool, most: float, done: dict,
                 near: float = 0):
        self.ids, self.p = ids, d.P[ids]
        self.lo, self.hi = v.min(0), v.max(0)
        self.size = float(np.linalg.norm(self.hi - self.lo))
        self.points = net(self.p, self.size)
        self.leaves, self.m = [self], int(d.M[ids[0]])
        self.v = v
        self.half = float(np.sort(box(v, d.area[ids], d.F[ids])[2])[1]) / 2 / PATCH
        self.gone = math.inf                                # how far the surface moves when the piece is left out
        self.near, self.close = near or 1, near > 0         # `near`: 0 for a size that is only seen from afar
        self.tops = tops(d, ids) if near == NEAR["walked"] else np.zeros((0, 3))
        key = (np.round((v - self.lo) * 1e4).astype(int).tobytes(), f.tobytes(), fixed, self.close, len(self.tops))
        if key not in done:                                 # the same shape twice is worked out once
            done[key] = [(n, x, w - self.lo, g, b) for n, x, w, g, b in self.work(d, v, f, collapse, fixed, most)]
        self.ways = [(n, x, w + self.lo, g, b) for n, x, w, g, b in done[key]]

    def work(self, d, v, f, collapse, fixed, most):
        shut, ref, longest = solid(self.p, f), tree(self.p), self.size
        round_ = hull(v)
        full = volume(self.p) if shut else volume(round_[0][round_[1]]) if round_ else 0
        got = [(len(f), 0.0, v, f, False)]
        wide = lambda q: np.abs(np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])).sum(0)      # its surface as seen along x, y and z
        was = wide(self.p)

        def moved(w, g) -> float:
            if not level(self.tops, w[g]):
                return math.inf
            x = away(self.points, tree(w[g]), most)
            return x if x == math.inf else max(x, away(net(w[g], longest, 6), ref, most))

        c, r, room = box(v, d.area[self.ids], d.F[self.ids])
        shapes = [c]
        if full > 0:                                        # a round bar: a box as thick as the bar, not as wide as it is across
            share = full / float(np.prod(np.maximum(room, 1e-3)))
            if 0.6 < share < 0.95:
                thin = np.where(np.arange(3) == room.argmax(), 1, math.sqrt(share))
                mid = c.mean(0)
                shapes.append(((c - mid) @ r.T * thin) @ r + mid)
        if len(f) > 12 or not shut:
            got += [(12, moved(w, BOX), w, BOX, True) for w in shapes if len(f) > 2]
        if self.close and shut and len(f) > 12 and not fixed and round_ and volume(round_[0][round_[1]]) < 1.02 * full:
            got += [(len(g), moved(w, g), w, g, False) for w, g in crisp(self.p, d.F[self.ids], d.area[self.ids]) if len(g) < len(f)]
        if len(f) > 12 and not fixed:
            starts = [(v, f), flat_faces(v, f)]
            if round_ and shut and volume(round_[0][round_[1]]) < 1.6 * full:
                starts.append(flat_faces(*round_, 3))
            for w, g in starts:
                if len(g) < 4:
                    continue
                n = min(len(g), len(f) - 1)
                collapse.load(w, g)
                bad = 0
                while n >= (FEWEST if shut else 2) and bad < 2:
                    a, b = (w, g) if n == len(g) else collapse(n)
                    b = b[np.linalg.norm(np.cross(a[b[:, 1]] - a[b[:, 0]], a[b[:, 2]] - a[b[:, 0]]), axis=1) > 1e-10]
                    n = min(n - 1, int(n * 0.75))
                    if len(b) < 2 or len(b) >= len(f) or shut and not (0.6 < volume(a[b]) / full < 1.6 and solid(a[b], b)):
                        continue
                    if not shut and (np.abs(wide(a[b]) - was) > 0.4 * was.max()).any():
                        continue                            # an open one must not end as a blade
                    x = moved(a, b)
                    bad += x == math.inf
                    got.append((len(b), x, a, b, False))
        got.sort(key=lambda c: (c[1], c[0]))
        ways = []
        for c in got:                                       # only those that are lighter than all that are nearer
            if c[1] < math.inf and (not ways or c[0] < ways[-1][0]):
                ways.append(c)
        return ways

    def at(self, t: float):
        """The lightest way within the distance; None when the piece may be left out."""
        return None if self.gone <= t else [w for w in self.ways if w[1] <= t][-1]


def tops(d: Body, ids: np.ndarray) -> np.ndarray:
    """Points on the level faces of a piece."""
    ids = ids[(d.F[ids][:, 2] > 0.999)]
    return samples(d.P[ids], 0.25, 4) if len(ids) else np.zeros((0, 3))


def level(points: np.ndarray, p: np.ndarray) -> bool:
    """True when the triangles are as high as the points where they lie under or over them."""
    if not len(points):
        return True
    down, off, over = tree(p).ray_cast, [], 0.5
    for x, y, z in points.tolist():
        hit = down((x, y, z + over), (0, 0, -1))
        if hit[2] is not None:
            off.append(abs(hit[3] - over))
    return bool(off) and max(off) <= LEVEL


def nearness(d: Body, pieces: list) -> list[float]:
    """How much closer than the size's own distance each piece is seen, by one who stands on the model: what they
    walk on (level, wide enough, room for a head above it), then what is beside it up to over their eyes."""
    cast, walked = tree(d.P).ray_cast, []
    for ids, _, _ in pieces:
        up = ids[d.F[ids][:, 2] > 0.999]
        if d.area[up].sum() < 0.1:
            continue
        p = d.P[up].reshape(-1, 3)
        if np.linalg.svd(p[:, :2] - p[:, :2].mean(0), compute_uv=False)[1] / math.sqrt(len(p)) < 0.03:
            continue                                        # a rim, not a floor
        at = [cells(3) @ d.P[t] + (0, 0, 0.01) for t in up[np.argsort(-d.area[up])[:12]]]
        free = [cast(q, (0, 0, 1), 1.8)[2] is None for q in np.concatenate(at).tolist()]
        if np.mean(free) > 0.3:
            walked.append((ids[0], p.min(0), p.max(0)))
    on = {i for i, *_ in walked}
    lo, hi = (np.array([w[k] for w in walked]).reshape(-1, 3) for k in (1, 2))
    out = []
    for ids, v, _ in pieces:
        beside = (v.min(0)[:2] < hi[:, :2] + 5).all(1) & (v.max(0)[:2] > lo[:, :2] - 5).all(1)
        eye = beside & (v.max(0)[2] > hi[:, 2] + 0.1) & (v.min(0)[2] < hi[:, 2] + 2.5)
        out.append(NEAR["walked"] if ids[0] in on else NEAR["eye"] if eye.any() else 1)
    return out


class Block:
    """Pieces as one box."""

    def __init__(self, d: Body, under: list, most: float):
        self.under = under
        self.ids = np.concatenate([u.ids for u in under])
        self.lo, self.hi = np.min([u.lo for u in under], 0), np.max([u.hi for u in under], 0)
        self.size = float(np.linalg.norm(self.hi - self.lo))
        self.points = np.concatenate([u.points for u in under])
        p = d.P[self.ids]
        self.v = np.concatenate([u.v for u in under])
        self.box, _, _ = box(self.v, d.area[self.ids], d.F[self.ids])
        q = self.box[BOX]
        self.moved = away(self.points, tree(q), most)
        self.leaves = [x for u in under for x in u.leaves]
        self.near = max(u.near for u in under)
        if self.moved < math.inf and not all(level(x.tops, q) for x in self.leaves):
            self.moved = math.inf
        if self.moved < math.inf:
            self.moved = max(self.moved, away(net(q, self.size, 8), tree(p), most))
        if self.moved < math.inf and len({x.m for x in self.leaves}) > 1:
            nor, _, mat = coat(d, self.ids, self.box)
            n, at = nor[::2, 0], (nor[::2, 0] * q[::2, 0]).sum(1)
            for x in self.leaves:                           # its colour is on the side of the box where it lies, or it goes
                side = np.abs(at - (x.points @ n.T)).min(0).argmin()
                self.moved = max(self.moved, x.half * d.other(x.m, int(mat[2 * side])))


def within(node, t: float, free: float, most: float) -> float:
    """What the distance is for this one, which may be seen from closer by."""
    return min(max(t / node.near, free), most)


def shape(node, t: float, free: float, most: float) -> list:
    """The lightest set of [(triangles, moved, vertices, faces, is a box, source triangles)] within the distance."""
    if isinstance(node, Piece):
        w = node.at(within(node, t, free, most))
        return [(*w, node.ids)] if w else []
    alone = [s for u in node.under for s in shape(u, t, free, most)]
    if node.moved <= within(node, t, free, most) and sum(s[0] for s in alone) >= 12:
        return [(12, node.moved, node.box, BOX, True, node.ids)]
    return alone


def left_out(d: Body, pieces: list[Piece], most: float) -> None:
    """How far each piece stands out from the larger ones beside it."""
    order = sorted(pieces, key=lambda p: -p.size)
    for i, p in enumerate(order):
        near = [q for q in order[:i] if (q.lo - most <= p.hi).all() and (q.hi + most >= p.lo).all()]
        if near:
            ids = np.concatenate([q.ids for q in near])
            t = tree(d.P[ids])
            p.gone = away(p.points, t, most)
            if p.gone < math.inf:
                under = d.M[ids[[t.find_nearest(x)[2] for x in p.points[::max(1, len(p.points) // 40)].tolist()]]]
                p.gone = max(p.gone, p.half * d.other(p.m, int(np.bincount(under).argmax())))


def blocks(d: Body, pieces: list, most: float) -> list:
    """Pieces that lie together, two by two, as long as one box is a fair shape for both."""
    nodes = list(pieces)
    tried: dict[tuple[int, int], Block] = {}
    while len(nodes) > 1:
        lo, hi = np.array([n.lo for n in nodes]), np.array([n.hi for n in nodes])
        gap = np.maximum(np.maximum(lo[:, None] - hi[None], lo[None] - hi[:, None]), 0).max(2)
        best = None
        for i in range(len(nodes)):
            gap[i, i] = math.inf
            for j in np.argsort(gap[i], kind="stable")[:6].tolist():
                if gap[i, j] > 2 * most:
                    continue
                a, b = sorted((i, j))
                key = id(nodes[a]), id(nodes[b])
                if key not in tried:
                    tried[key] = Block(d, [nodes[a], nodes[b]], most)
                if tried[key].moved < math.inf and (best is None or tried[key].moved < best[0]):
                    best = tried[key].moved, a, b, tried[key]
        if not best:
            break
        _, a, b, one = best
        nodes = [n for k, n in enumerate(nodes) if k not in (a, b)] + [one]
    return nodes


def whole_box(d: Body, most: float, group: int = 0) -> list | None:
    """One closed box as large as all of the group, where that is what it looks like: from each of three sides nothing
    is seen past it, and it is nowhere further off than allowed. A colour or a groove may go."""
    some = np.flatnonzero((d.area > 1e-12) & (d.G == group))
    p = d.P[some]
    lo, hi = p.reshape(-1, 3).min(0), p.reshape(-1, 3).max(0)
    size, t = hi - lo, tree(p)
    if size.min() < 1e-3:
        return None
    n = 40
    at = (np.stack(np.meshgrid(range(n), range(n)), -1).reshape(-1, 2) + 0.5) / n
    for k in range(3):
        a, b = [i for i in range(3) if i != k]
        q = np.empty((n * n, 3))
        q[:, a], q[:, b], q[:, k] = lo[a] + at[:, 0] * size[a], lo[b] + at[:, 1] * size[b], lo[k] - 0.1
        way = np.eye(3)[k].tolist()
        if np.mean([t.ray_cast(x, way)[2] is None for x in q.tolist()]) > 1 - FULL:
            return None
    c = corners(lo, hi, np.eye(3), 0)
    q = c[BOX]
    moved = max(away(net(p, float(np.linalg.norm(size))), tree(q), most), away(net(q, float(np.linalg.norm(size)), 8), t, most))
    return None if moved == math.inf else [(12, moved, c, BOX, True, some)]


def lighter(d: Body, limit: int, free: float, most: float, before: dict[int, int], close: bool = False) -> tuple[list, float, set[int]]:
    """The shapes of a size, how far its surface moved, and the groups that would be heavier than `before`, the triangles
    of each at the size before: those stay as they were there, count as that many, and have no shapes here.
    `close`: it is also seen by one who stands on it."""
    clear = np.array([n in d.clear for n in d.names])[d.M]
    pieces = groups(d, close)
    closed = np.zeros(len(d.P), bool)
    for ids, _, f in pieces:
        closed[ids] = solid(d.P[ids], f)
    unseen = hidden_apart(d, closed, clear, d.G)
    collapse, done = Collapse(), {}
    pieces = [p for p in pieces if not unseen[p[0]].all()]
    near = nearness(d, pieces) if close else [0] * len(pieces)
    pieces = [Piece(d, ids, v, f, collapse, d.names[d.M[ids[0]]] in d.own, most, done, x) for (ids, v, f), x in zip(pieces, near)]
    collapse.close()
    if not pieces:
        raise ValueError("nothing of it can be seen")
    nodes, of = [], []                                      # `of`: the group of each node
    for g in np.unique(d.G).tolist():                       # the largest piece of each group is never left out
        mine = [p for p in pieces if d.G[p.ids[0]] == g]
        left_out(d, mine, most)
        nodes += blocks(d, mine, most)
        of += [g] * (len(nodes) - len(of))
    free, last = min(free, most), most * max(n.near for n in nodes)
    steps = [t for t in np.geomspace(1e-4, last, 90).tolist() if t > free] or [last]

    def heavy(got: list) -> dict[int, int]:
        out = dict.fromkeys(of, 0)
        for g, shapes in zip(of, got):
            out[g] += sum(s[0] for s in shapes)
        return out
    count = lambda got: sum(min(n, before.get(g, n)) for g, n in heavy(got).items())
    steps = [free, *steps]
    for k, t in enumerate(steps):
        got = [shape(n, t, free, most) for n in nodes]
        if count(got) <= limit:
            break
    at = [k] * len(nodes)                                   # what is left of the limit goes where the surface moved most
    off = lambda i: max([s[1] for s in got[i]] + [p.gone for p in nodes[i].leaves if p.gone <= within(p, steps[at[i]], free, most)])
    todo = set(range(len(nodes)))
    while todo:
        i = max(todo, key=lambda i: off(i) * nodes[i].near)
        if not at[i] or off(i) <= free:
            todo.discard(i)
            continue
        at[i] -= 1
        better = shape(nodes[i], steps[at[i]], free, most)
        if count([*got[:i], better, *got[i + 1:]]) > limit:
            at[i] += 1
            todo.discard(i)
        else:
            got[i] = better
    same = {g for g, n in heavy(got).items() if n > before.get(g, n)}
    return [s for g, x in zip(of, got) if g not in same for s in x], max((off(i) for i, g in enumerate(of) if g not in same), default=0.0), same


def coat(d: Body, ids: np.ndarray, v: np.ndarray):
    """Flat normals, and each side of a box in the material that most of the surface behind it has."""
    P, F, U, M, area = d.P[ids], d.F[ids], d.U[ids], d.M[ids], d.area[ids]
    near = tree(P).find_nearest
    nor, uv, mat = [], [], []
    for a, b in BOX.reshape(-1, 2, 3):
        q = v[np.stack([a, b])]
        n = np.cross(q[0, 1] - q[0, 0], q[0, 2] - q[0, 0])
        n /= max(np.linalg.norm(n), 1e-20)
        size = np.maximum(area, 0) * np.maximum(F @ n, 0) ** 2
        votes: dict[int, int] = {}
        for p in (cells(6) @ q).reshape(-1, 3).tolist():
            i = near(p)[2]
            if F[i] @ n > 0.5:
                votes[int(M[i])] = votes.get(int(M[i]), 0) + 1
        m = max(votes, key=votes.get) if votes else int(M[size.argmax()])
        i = np.where(M == m, size, -1).argmax()             # the largest face that looks this way lends its map
        e, g = P[i][1] - P[i][0], P[i][2] - P[i][0]
        du, dv = U[i][1] - U[i][0], U[i][2] - U[i][0]
        if F[i] @ n > 0.7:
            k = np.linalg.lstsq(np.stack([e, g]), np.stack([du, dv]), rcond=None)[0]
        else:                                               # none does: as dense as that one, along the side
            x = q[0, 1] - q[0, 0]
            x = x / max(np.linalg.norm(x), 1e-20)
            k = np.stack([x, np.cross(n, x)], 1) * math.sqrt(abs(du[0] * dv[1] - du[1] * dv[0]) / max(2 * area[i], 1e-12))
        nor.append(np.broadcast_to(n, (2, 3, 3)))
        uv.append((q - P[i][0]) @ k + U[i][0])
        mat += [m, m]
    return np.concatenate(nor).copy(), np.concatenate(uv), np.array(mat)


def drawn(d: Body, got: list, moved: float) -> list:
    """[corners, normals, UVs, materials, groups] of the shapes."""
    out, none = [], np.zeros(len(d.P), bool)
    for n, _, v, f, is_box, ids in got:
        if is_box:
            nor, uv, mat = coat(d, ids, v)
        elif n == len(ids):                                 # as it was
            nor, uv, mat = d.N[ids].copy(), d.U[ids].copy(), d.M[ids]
        else:
            _, nor, uv, mat = dress(d, ids, none, v, f, max(moved, 0.002))
            join(f, nor, uv)
        out.append((v[f], nor, uv, mat, np.full(len(f), d.G[ids[0]])))
    return [np.concatenate(x) for x in zip(*out)]


def distinct(P, N, U, M, G) -> list:
    """Without the triangles an importer leaves out: those with a corner twice, and the second of two alike in a mesh."""
    row = np.concatenate([P, N, U, *(np.broadcast_to(x[:, None, None], (*P.shape[:2], 1)) for x in (M, G))], 2).reshape(-1, 10)
    i = np.sort(np.unique(np.round(row, 5), axis=0, return_inverse=True)[1].reshape(-1, 3), axis=1)
    first = np.zeros(len(i), bool)
    first[np.unique(i, axis=0, return_index=True)[1]] = True
    keep = first & (i[:, 0] != i[:, 1]) & (i[:, 1] != i[:, 2])
    return [a[keep] for a in (P, N, U, M, G)]


def inside_out(P: np.ndarray, G: np.ndarray) -> list[np.ndarray]:
    """The closed shapes that look inward, each as its triangles: Unity draws no back faces, so one sees into them."""
    if len(there := np.unique(G)) > 1:                      # two groups that touch are two shapes
        return [i[x] for i in (np.flatnonzero(G == g) for g in there) for x in inside_out(P[i], G[i])]
    f = weld(P.reshape(-1, 3)).reshape(-1, 3)
    ok = np.flatnonzero((f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2]))
    if not len(ok):
        return []
    f = f[ok]
    piece = apart(f)
    order = np.argsort(piece, kind="stable")
    out = []
    for i in np.split(order, np.flatnonzero(np.diff(piece[order])) + 1):
        if len(i) > 3 and volume(P[ok[i]]) < -1e-9 and solid(P[ok[i]][:, ::-1], f[i][:, ::-1]):
            out.append(ok[i])
    return out


# ------------------------------------------------------------------ what a dropped part had covered

def closed_again(d: Body, keep: np.ndarray) -> Body:
    """For a blend a person changed: the hidden triangles are gone from it, so its pieces are open where
    they stood on or in another of their group. Such a hole is closed, or the piece could not be made simpler as a solid,
    and would be seen through once the other one is left out. Any other hole is meant to be one."""
    more = []
    for ids, v, f in groups(d):
        if not keep[ids[0]]:
            continue
        beside = (d.P.min(1) <= v.max(0) + 0.05).all(1) & (d.P.max(1) >= v.min(0) - 0.05).all(1)
        beside[ids] = False
        beside &= d.G == d.G[ids[0]]
        if not beside.any():
            continue
        rest, outward = tree(d.P[beside]), d.F[beside]

        def covered(t) -> bool:                             # on the surface of another piece, or behind it
            for x in (cells(3) @ t).tolist():
                at, _, i, far = rest.find_nearest(x)
                if far > 5 * GAP and (np.array(x) - at) @ outward[i] > 0:
                    return False
            return True
        e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
        n = len(v)
        there = e[~np.isin(e[:, 0] * n + e[:, 1], e[:, 1] * n + e[:, 0])]      # an edge with one side only
        if len(there) < 3:
            continue
        ring = loose(np.stack([there[:, 0], there[:, 1], there[:, 1]], 1))
        rims = [there[ring == j] for j in range(ring.max() + 1)]
        planes: list[tuple[np.ndarray, float, list]] = []
        for rim in rims:                                    # the rims in one plane together: a hole may have an island
            p = v[np.unique(rim)]
            if len(p) < 3:
                continue
            s, way = np.linalg.svd(p - p.mean(0), full_matrices=False)[1:]
            if s[2] / math.sqrt(len(p)) > max(0.003, 0.1 * s[1] / math.sqrt(len(p))):
                continue
            at = float(way[2] @ p.mean(0))
            same = next((x for x in planes if abs(x[0] @ way[2]) > 0.999 and abs(x[0] @ p.mean(0) - x[1]) < 0.003), None)
            if same:
                same[2].append(rim)
            else:
                planes.append((way[2], at, [rim]))
        for normal, _, rim in planes:
            rim = np.concatenate(rim)
            bm = bmesh.new()
            vs = {i: bm.verts.new(v[i].tolist()) for i in np.unique(rim).tolist()}
            for a, b in rim.tolist():
                if not bm.edges.get((vs[a], vs[b])):
                    bm.edges.new((vs[a], vs[b]))
            bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=False, edges=bm.edges[:], normal=normal.tolist())
            q = np.array([[x.co[:] for x in t.verts] for t in bm.faces]).reshape(-1, 3, 3)
            bm.free()
            q = np.array([t for t in q if covered(t)]).reshape(-1, 3, 3)
            if not len(q):
                continue
            # which way out: a rim edge runs the other way round in the triangle that closes it
            ends = {tuple(np.round(np.concatenate([v[a], v[b]]), 5)) for a, b in rim.tolist()}
            again = sum(tuple(np.round(np.concatenate([t[i], t[(i + 1) % 3]]), 5)) in ends for t in q for i in range(3))
            back = sum(tuple(np.round(np.concatenate([t[(i + 1) % 3], t[i]]), 5)) in ends for t in q for i in range(3))
            more.append((q[:, ::-1] if again > back else q, ids[0]))
    out = d.only(keep)
    if not more:
        return out
    P, N, U, M, K = [out.P], [out.N], [out.U], [out.M], [out.K]
    for q, i in more:
        n = np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0])
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)
        side = np.eye(3)[np.argsort(np.abs(n[0]))[:2]]
        P.append(q), N.append(np.repeat(n[:, None], 3, 1)), U.append(q @ side.T)
        M.append(np.full(len(q), d.M[i])), K.append(np.full(len(q), d.K[i]))
    return Body(*(np.concatenate(x) for x in (P, N, U, M, K)), d.parts, d.names, d.group)


# ------------------------------------------------------------------ the file for the game export

class Glb:
    """The master's GLB with its meshes replaced: materials, pictures and lamps stay byte for byte."""

    def __init__(self, path: Path):
        self.g, b = read_glb(path)
        self.b = bytearray(b)

    def add(self, a: np.ndarray, kind: str, what: int) -> int:
        self.b += bytes(-len(self.b) % 4)
        g = self.g
        g.setdefault("bufferViews", []).append({"buffer": 0, "byteOffset": len(self.b), "byteLength": a.nbytes, "target": what})
        self.b += a.tobytes()
        x = {"bufferView": len(g["bufferViews"]) - 1, "componentType": 5126 if a.dtype == np.float32 else 5125, "count": len(a), "type": kind}
        if what == 34962 and kind == "VEC3":
            x |= {"min": a.min(0).tolist(), "max": a.max(0).tolist()}
        g["accessors"].append(x)
        return len(g["accessors"]) - 1

    def mesh(self, P, N, U, M) -> list[dict]:
        """Primitives, one a material. In Blender's axes, V up; the file has Y up, V down."""
        out = []
        for m in np.unique(M).tolist():
            i = M == m
            turn = lambda a: np.stack([a[..., 0], a[..., 2], -a[..., 1]], -1).reshape(-1, 3)
            uv = U[i].reshape(-1, 2)
            row = np.concatenate([turn(P[i]), turn(N[i]), uv[:, :1], 1 - uv[:, 1:]], 1).astype(np.float32)
            _, first, back = np.unique(np.round(row, 5), axis=0, return_index=True, return_inverse=True)
            row = row[first]
            out.append({"attributes": {"POSITION": self.add(row[:, :3].copy(), "VEC3", 34962), "NORMAL": self.add(row[:, 3:6].copy(), "VEC3", 34962),
                                       "TEXCOORD_0": self.add(row[:, 6:].copy(), "VEC2", 34962)},
                        "indices": self.add(back.ravel().astype(np.uint32), "SCALAR", 34963), **({"material": m} if m >= 0 else {})})
        return out

    def save(self, path: Path, root: str, sizes: list[tuple[str, list[dict]]]) -> None:
        g, lamps = self.g, []
        fits([name for name, _ in sizes])
        todo = [(i, np.eye(4)) for i in g["scenes"][g.get("scene", 0)].get("nodes", [])]
        while todo:
            i, m = todo.pop(0)
            n = g["nodes"][i]
            m = m @ local(n)
            todo += [(c, m) for c in n.get("children", [])]
            if "mesh" not in n and not n.get("children") and n.get("extensions"):
                lamps.append({**{k: v for k, v in n.items() if k not in ("translation", "rotation", "scale")}, "matrix": m.T.ravel().tolist()})
        g["meshes"] = [{"name": name, "primitives": p} for name, p in sizes]
        nodes = [{"name": name, "mesh": i} for i, (name, _) in enumerate(sizes)] + lamps
        g["nodes"] = [{"name": root, "children": list(range(1, len(nodes) + 1))}, *nodes]
        g["scenes"], g["scene"] = [{"nodes": [0]}], 0
        self.write(path)

    def lift(self, path: Path, groups: list[tuple[str, set, list[dict]]]) -> None:
        """The file as it is, but for the parts of each group: they become one mesh, (name, its parts, primitives)."""
        g, gone = self.g, set().union(*(parts for _, parts, _ in groups))
        fits([name for name, *_ in groups])
        for n, _, part in nodes(g):
            if "mesh" in n and part in gone:
                del n["mesh"]
                n["gone"] = not n.get("children")
        stay = [i for i, n in enumerate(g["nodes"]) if not n.pop("gone", False)]
        top = g["scenes"][g.get("scene", 0)]
        for x, k in [(top, "nodes"), *((n, "children") for n in g["nodes"] if "children" in n)]:
            x[k] = [stay.index(i) for i in x[k] if i in stay]
        g["nodes"] = [g["nodes"][i] for i in stay]
        first = g["nodes"][top["nodes"][0]] if len(top["nodes"]) == 1 else {"mesh": 0}
        under = first.setdefault("children", []) if "mesh" not in first and np.abs(local(first) - np.eye(4)).max() < 1e-9 else top["nodes"]
        for name, _, p in groups:
            under.append(len(g["nodes"]))
            g["nodes"].append({"name": name, "mesh": len(g["meshes"])})
            g["meshes"].append({"name": name, "primitives": p})
        self.write(path)

    def write(self, path: Path) -> None:
        g = self.g
        self.b += bytes(-len(self.b) % 4)
        g["buffers"] = [{"byteLength": len(self.b)}]
        j = json.dumps(g, ensure_ascii=False).encode()
        j += b" " * (-len(j) % 4)
        path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(j) + len(self.b)) + struct.pack("<I4s", len(j), b"JSON") + j
                         + struct.pack("<I4s", len(self.b), b"BIN\0") + self.b)


def fits(names: list[str]) -> None:
    long = max(names, key=lambda n: len(n.encode()))
    if bpy.app.version < (5, 0) and len(long.encode()) > 63:
        raise ValueError(f"Blender {bpy.app.version_string.split()[0]} cuts a name after 63 letters, and {long} is longer. "
                         "Give the group a shorter id, or use Blender 5")


def nodes(g: dict) -> list[tuple[dict, np.ndarray, str]]:
    """(node, where it stands in the model, its part), the part as Draft reads it."""
    out, todo = [], [(i, np.eye(4), None) for i in g["scenes"][g.get("scene", 0)].get("nodes", [])]
    while todo:
        i, m, part = todo.pop(0)
        n = g["nodes"][i]
        m, part = m @ local(n), (n.get("extras") or {}).get("part") or part
        todo += [(c, m, part) for c in n.get("children", [])]
        out.append((n, m, str(part or n.get("name") or f"node_{i}")))
    return out


def master_mesh(glb: Glb, d: Draft, at: np.ndarray, group: int) -> list[dict]:
    """LOD0 of a group: the master's own primitives, when nothing between them and the root moves them.
    `at`: the group of each part of `d`."""
    out, mine = [], {name for (name, _), g in zip(d.parts, at) if g == group}
    for n, m, part in nodes(glb.g):
        if "mesh" in n and part in mine:
            if np.abs(m - np.eye(4)).max() > 1e-9:
                i = at[d.K] == group
                return glb.mesh(d.P[i], d.N[i], d.U[i], d.M[i])
            out += [p for p in glb.g["meshes"][n["mesh"]]["primitives"] if p.get("mode", 4) == 4]
    return out


# ------------------------------------------------------------------ pictures

def pictures(out: Path, glb: Path, d: Draft, made: list[dict], shown: list[float], meshes: list[set]) -> None:
    """Each size, still and moving, from the same camera and as large, then as large as Unity shows it where it changes."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb.resolve()))
    for ob in [x for x in bpy.data.objects if x.type in ("CAMERA", "LIGHT")]:
        bpy.data.objects.remove(ob)
    sc = bpy.context.scene
    stage(sc)
    for m in bpy.data.materials:
        m.use_backface_culling = True                       # as Unity does, whatever the file says
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    look = views(argparse.Namespace(views=None), d)[0]
    at, to = Vector(look["at"]), Vector(look["target"])
    size = float(np.ptp(d.P.reshape(-1, 3), axis=0).max())
    half = math.tan(look["fov"] / 2) * HIGH / WIDE
    cam.rotation_euler, cam.data.angle, cam.data.clip_start = (to - at).to_track_quat("-Z", "Y").to_euler(), look["fov"], 0.01
    (out / "review").mkdir(exist_ok=True)
    for x, mine in zip(made, meshes):
        for ob in sc.objects:
            if ob.type == "MESH":
                ob.hide_render = ob.name not in mine
        h = shown[max(0, x["level"] - 1)]
        far = max(size / (2 * h * half), (at - to).length)
        for f, away_ in (("picture", (at - to).length), ("far", far)):
            name = f"lod{x['level']}{'_far' if f == 'far' else ''}.jpg"
            cam.location = to + (at - to).normalized() * away_
            cam.data.clip_end = away_ + 4 * size + 10
            sc.render.filepath = str((out / "review" / name).resolve())
            bpy.ops.render.render(write_still=True)
            x[f] = f"review/{name}" if f == "picture" else {
                "picture": f"review/{name}", "screenHeight": h, "distance": round(size / (2 * h * math.tan(math.radians(30))), 1)}


# ------------------------------------------------------------------ make

def make(o) -> dict:
    began = time.time()
    out = Path(o.out)
    want = {int(x["level"]): x for x in (json.loads(Path(o.lods).read_text(encoding="utf-8")) if o.lods else [])}
    shown = [float(want[i].get("screenHeight") or SHOWN[i]) if i in want else SHOWN[i] for i in (0, 1)]
    src = out / f"{o.name}_original.glb"
    d, glb, moving = Draft(src), Glb(src), read_moving(o.moving)
    at, root = group_of(d.parts, moving), camel(o.name)
    mesh = lambda g, end="": f"SM_{root}{'__' + moving[g - 1]['id'] if g else ''}{end}"
    empty = [m["id"] for k, m in enumerate(moving, 1) if not (at[d.K] == k).any()]
    if empty:
        raise ValueError(f"nothing is left of the group {empty[0]}: {', '.join(moving[[m['id'] for m in moving].index(empty[0])]['parts'])}")
    if not want:
        glb.lift(out / f"{o.name}_sizes.glb", [(mesh(k), set(m["parts"]), master_mesh(glb, d, at, k)) for k, m in enumerate(moving, 1)])
        return {"lods": [], "moving": [{"id": m["id"], "meshes": [{"level": 0, "mesh": mesh(k), "triangles": int((at[d.K] == k).sum())}]}
                                       for k, m in enumerate(moving, 1)], "seconds": round(time.time() - began, 1)}
    names = [m.get("name", "") for m in glb.g.get("materials", [])]
    textured = lambda m: "baseColorTexture" in m.get("pbrMetallicRoughness", {})
    clear = {m.get("name") for m in glb.g.get("materials", []) if m.get("alphaMode", "OPAQUE") != "OPAQUE" or "KHR_materials_transmission" in m.get("extensions", {})}
    listed = {"M_" + m["name"]: m for f, k in ((Path(o.materials) / "materials.json", "materials"), (out / "materials" / "new.json", None)) if f.is_file()
              for x in [json.loads(f.read_text(encoding="utf-8"))] for m in (x[k] if k else x)}
    own = {m.get("name") for m in glb.g.get("materials", []) if textured(m)} - set(listed)      # a picture that fits its surface: not to be bent
    look = {n: lab(m.get("colour") or [srgb(c) for c in m["plain"]["base"][:3]]) for n, m in listed.items()
            if m.get("colour") or m.get("plain", {}).get("kind") == "flat"}
    if (out / "whole.npz").is_file():
        z = np.load(out / "whole.npz")
        there = z["names"].tolist()                         # a material only hidden triangles had is not in the file
        m = np.array([names.index(n) if n in names else 0 for n in there])[z["M"]]
        parts = [tuple(x) for x in z["parts"].tolist()]
        whole, made_here = Body(z["P"], z["N"], z["U"], m, z["K"], parts, names, group_of(parts, moving)), True
    else:
        whole, made_here = Body(d.P, d.N, d.U, d.M, d.K, d.parts, names, at), False
    size = float(np.ptp(d.P.reshape(-1, 3), axis=0).max())
    k, G = kept(d.parts, at, 1)[d.K], at[d.K]
    last = d.P[k], d.N[k], d.U[k], d.M[k], G[k]
    edge = d.P.reshape(-1, 3).min(0), d.P.reshape(-1, 3).max(0)
    each = np.unique(G).tolist()                            # 0, what stands still, comes first when there is some
    sizes = [(mesh(g, "_LOD0"), master_mesh(glb, d, at, g)) for g in each]
    counts = [{g: int((G == g).sum()) for g in each}]
    made = [{"level": 0, "mesh": sizes[0][0], "limit": want[0]["limit"] if 0 in want else None, "triangles": len(d.P), "moved": 0.0}]
    place = lambda p: {tuple(x) for x in np.round(p.mean(1), 3).tolist()}
    there = place(d.P)                                      # LOD0 has holes where nobody looks: its shapes are whole in the other file
    wrong = {0: [whole.P[i] for i in inside_out(whole.P, whole.G) if place(whole.P[i]) & there]}
    for level in sorted(x for x in want if x):
        keep = kept(whole.parts, whole.group, level)[whole.K]
        if not keep.any():
            raise ValueError(f"LOD{level} would be empty: the model has no part of the level {' or '.join(KEPT[level])}")
        body = whole.only(keep) if made_here else closed_again(whole, keep)
        body.clear, body.own, body.look = clear, own, look
        pixel = size / (shown[level - 1] * SCREEN)
        limit = min(int(want[level]["limit"]), made[-1]["triangles"])       # never heavier than the size before
        free = FREE * pixel
        before = counts[-1] if moving else {}               # one mesh alone: the limit is enough
        weigh = lambda: {g: before[g] if g in same else sum(s[0] for s in got if body.G[s[5][0]] == g) for g in each}
        got, moved, same = lighter(body, limit, min(free, CLOSE), min(MOST * pixel, LOOSE), before, True) if level == 1 else lighter(body, limit, free, MOST * pixel, before)
        if level == 1 and sum(weigh().values()) > limit:    # then only as good as from afar
            got, moved, same = lighter(body, limit, free, MOST * pixel, before)
        heavy = weigh()
        for g in sorted(each, key=lambda g: -heavy[g]):     # still over the limit: a group that looks like a box is one
            if sum(heavy.values()) > limit and heavy[g] > 12 and (one := whole_box(body, MOST * pixel, g)):
                rest = [s for s in got if body.G[s[5][0]] != g]
                got, moved, heavy[g] = rest + one, max(one[0][1], moved if rest else 0), 12
                same.discard(g)
        there = [drawn(body, got, moved)] if got else []
        if same:                                            # it has all that its group has here, and lacks only what nobody sees
            i = np.isin(last[4], list(same))
            there, moved = [*there, [a[i] for a in last]], max(moved, made[-1]["moved"])
        P, N, U, M, G = (np.concatenate(x) for x in zip(*there))
        if len(P) > made[-1]["triangles"] or level == 1 and k.all() and moved > CLOSE and len(last[0]) <= limit:
            # never heavier than the size before, nor further off when that one, which lacks no part, fits: it does for both
            (P, N, U, M, G), moved = last, made[-1]["moved"]
        P = np.clip(P, *edge)                               # a box round a slanted piece may stick out: the model stays as large
        P, N, U, M, G = last = distinct(P, N, U, M, G)
        wrong[level] = [P[i] for i in inside_out(P, G)]
        counts.append({g: int((G == g).sum()) for g in each})
        if min(counts[-1].values()) < 1:
            raise ValueError(f"{mesh(next(g for g in each if not counts[-1][g]), f'_LOD{level}')} would be empty")
        sizes += [(mesh(g, f"_LOD{level}"), glb.mesh(*(a[G == g] for a in (P, N, U, M)))) for g in each]
        made.append({"level": level, "mesh": mesh(each[0], f"_LOD{level}"), "limit": int(want[level]["limit"]), "triangles": len(P), "moved": round(moved, 4)})
    for x in made:
        x["met"], bad = x["limit"] is None or x["triangles"] <= x["limit"], wrong[x["level"]]
        if not x["met"]:
            why = ("the quality of the order lets no surface move further. A lighter quality or a simpler draft may fit" if not x["level"] else
                   f"with fewer its outline would move more than {MOST * size / (shown[x['level'] - 1] * SCREEN) * 100:.1f} cm")
            x["why"] = f"LOD{x['level']} has {x['triangles']} triangles, {x['triangles'] - x['limit']} over the limit of {x['limit']}: {why}"
        if bad:
            x["insideOut"], (a, b, c) = len(bad), np.concatenate(max(bad, key=lambda p: np.ptp(p.reshape(-1, 3), axis=0).max())).mean(0)
            x["why"] = "; ".join([*([x["why"]] if "why" in x else []),
                                  f"LOD{x['level']} has {len(bad)} closed shape{'s' * (len(bad) > 1)} inside out, the largest at {a:.2f}, {c:.2f}, {-b:.2f}: Unity shows its inner side"])
    f = out / f"{o.name}_sizes.glb"
    glb.save(f, root, sizes)
    pictures(out, f, d, made, shown, [{mesh(g, f"_LOD{x['level']}") for g in each} for x in made])
    groups_ = [{"id": m["id"], "meshes": [{"level": x["level"], "mesh": mesh(k, f"_LOD{x['level']}"), "triangles": n[k]} for x, n in zip(made, counts)]}
               for k, m in enumerate(moving, 1)]
    return {"lods": made, **({"moving": groups_} if moving else {}), "seconds": round(time.time() - began, 1)}


def main() -> None:
    a = argparse.ArgumentParser(prog="sizes.py")
    a.add_argument("out")
    a.add_argument("--name", required=True)
    a.add_argument("--materials", required=True, help="the library: a picture that is not in it fits one surface only")
    a.add_argument("--lods", help="a JSON file: the limits of the order")
    a.add_argument("--moving", help="a JSON file: the groups of parts that move, as in the order")
    o = a.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    print("RESULT", json.dumps(make(o), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"FAILED {e}", flush=True)
        sys.exit(1)
