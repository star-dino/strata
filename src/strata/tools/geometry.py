# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Read-only diagnostics for evaluated Blender surfaces. No pass/fail thresholds."""

import argparse
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

try:
    import numpy as np
except ImportError:
    # Keep CLI help and argument validation available outside Blender.
    np = None


def _frame(t, eps):
    edges = np.roll(t, -1, axis=0) - t
    lengths = np.linalg.norm(edges, axis=1)
    # Remove the component along the longest edge before taking the cross
    # product. Nearly parallel long edges otherwise lose narrow folds.
    i = lengths.argmax()
    if lengths[i] <= eps:
        return None
    base, side = edges[i] / lengths[i], edges[i - 1]
    n = np.cross(side - (side @ base) * base, base)
    height = np.linalg.norm(n)
    if height <= eps:
        return None
    n /= height
    return n, np.cross(n, edges) / lengths[:, None]


def _cuts(t, distances):
    # Intersect each edge with the given plane(s). Include vertices separately.
    points = []
    for d in distances:
        for i in range(3):
            j = i - 1
            if d[i] < 0 < d[j] or d[j] < 0 < d[i]:
                points.append(t[i] + (t[j] - t[i]) * (d[i] / (d[i] - d[j])))
    return points


def _gaps(points, vertices, sides):
    """Signed distance to each inward edge plane, positive on the inside."""
    return np.einsum("pij,ij->pi", points[:, None] - vertices, sides)


def classify(a, b, eps):
    """Return (kind, witness or None) for two (3,3) triangles and a length tolerance.

    Count transverse, interior intersections only as crossing. Treat coplanar
    area overlap separately from point/edge contact. Tolerance applies to
    signed distances, not closest-point distance. Ignore mesh adjacency here.
    """
    if not np.isfinite(eps) or eps < 0:
        raise ValueError("eps must be a finite nonnegative distance")
    vertices = np.vstack((a, b)).astype(np.float64)
    if not np.isfinite(vertices).all():
        return "uncertain", None
    origin = vertices.min(axis=0)
    vertices -= origin
    tiny = 64 * np.finfo(float).eps * vertices.max()
    tol = max(eps, tiny)
    a, b = vertices[:3], vertices[3:]
    fa, fb = _frame(a, tol), _frame(b, tol)
    if fa is None or fb is None:
        return "uncertain", None
    na, sa = fa
    nb, sb = fb
    da, db = (a - b[0]) @ nb, (b - a[0]) @ na
    if any(d.min() > tol or d.max() < -tol for d in (da, db)):
        return "separate", None

    flat = max(abs(da).max(), abs(db).max()) <= tol
    # In a common plane, clip against edge lines instead of the face plane.
    ca = _gaps(a, b, sb).T if flat else [da]
    cb = _gaps(b, a, sa).T if flat else [db]
    points = np.array([*vertices, *_cuts(a, ca), *_cuts(b, cb)])
    sides = np.vstack((sa, sb))
    gaps = _gaps(points, vertices, sides)
    depth = np.maximum(abs((points - a[0]) @ na), abs((points - b[0]) @ nb))
    error = np.maximum(-gaps.min(axis=1), depth)
    keep = error <= tiny
    if not flat:
        # Plane cuts include near-endpoint intersections. An uncut vertex
        # merely close to a tilted plane must not extend their segment.
        keep[: len(vertices)] &= np.concatenate((da, db)) == 0
    exact = points[keep]
    if not len(exact):
        i = error.argmin()
        if error[i] <= tol:
            return "touch", (points[i] + origin).tolist()
        return "separate", None

    if flat:
        p = exact.mean(axis=0)
    else:
        # Witness the segment interior even when an endpoint occurs twice.
        param = exact @ np.cross(na, nb)
        p = (exact[param.argmin()] + exact[param.argmax()]) / 2
    kind = "touch"
    if ((p - vertices) * sides).sum(axis=1).min() > tol:
        if flat:
            kind = "coplanar"
        elif all(d.min() < -tol and d.max() > tol for d in (da, db)):
            kind = "crossing"
    return kind, (p + origin).tolist()


def column(seq, key, width=1, dtype="i"):
    values = np.empty(len(seq) * width, dtype=dtype)
    if len(seq):
        seq.foreach_get(key, values)
    return values.reshape(-1, width) if width > 1 else values


def boundary_summary(edges):
    neighbors = defaultdict(list)
    for a, b in edges.tolist():
        neighbors[a].append(b)
        neighbors[b].append(a)
    irregular = sum(len(v) != 2 for v in neighbors.values())
    rings = []
    while neighbors:
        stack = [next(iter(neighbors))]
        size = 0
        closed = True
        while stack:
            adjacent = neighbors.pop(stack.pop(), None)
            if adjacent is not None:
                size += 1
                closed &= len(adjacent) == 2
                stack.extend(adjacent)
        if closed:
            rings.append(size)
    return sorted(rings), irregular


def topology(me, coords, limit, shell):
    # A two-face edge must be traversed once from each endpoint.
    edges = column(me.edges, "vertices", 2)
    ids = column(me.loops, "edge_index")
    starts = column(me.loops, "vertex_index")
    slot = np.repeat(column(me.polygons, "material_index"), column(me.polygons, "loop_total"))
    is_shell = np.isin(slot, list(shell))
    result, invalid = edge_report(edges, ids, starts, coords, limit)
    if is_shell.any() and not is_shell.all():
        # Cutting at the material-role boundary may expose a rim seam.
        for role, selected in (("surface", ~is_shell), ("shell", is_shell)):
            sub, _ = edge_report(edges, ids[selected], starts[selected], coords, limit)
            sub.pop("wire")
            sub.pop("wire_samples")
            result[role] = sub
    # A slot split along a material seam is an open patch.
    incident = np.empty(len(edges), dtype=slot.dtype)
    incident[ids] = slot
    invalid[ids[slot != incident[ids]]] = True
    return result, set(slot[invalid[ids]])


def edge_report(edges, ids, starts, coords, limit):
    count = np.bincount(ids, minlength=len(edges))
    balance = np.bincount(ids, weights=np.where(starts == edges[ids, 0], 1, -1), minlength=len(edges))
    conflicts = (count == 2) & (balance != 0)
    rings, irregular = boundary_summary(edges[count == 1])
    result = {"boundary_ring_sizes": rings, "irregular_boundary_vertices": irregular}
    for label, mask in [
        ("boundary", count == 1),
        ("wire", count == 0),
        ("multi_face", count > 2),
        ("winding_conflict", conflicts),
    ]:
        indices = np.flatnonzero(mask)
        result[label] = len(indices)
        result[label + "_samples"] = [
            {"edge": int(i), "vertices": edges[i].tolist(), "xyz": coords[edges[i]].tolist()}
            for i in indices[:limit]
        ]
    return result, (count != 2) | conflicts


def normalize(v):
    length = np.linalg.norm(v, axis=-1)
    np.divide(v, length[..., None], out=v, where=length[..., None] > 0)
    return length


def seam_report(p, tris, face, loops, cn, ids, measured, axis, limit):
    """Describe the exact world origin plane, without inferring seam intent."""
    dim = "xyz".index(axis)
    row, col = np.nonzero(p[tris[ids], dim] == 0)
    ok = measured[row, col]
    t, k = ids[row[ok]], col[ok]
    values = cn[loops[t, k], dim] if len(t) else np.empty(0)
    samples = []
    for i in np.argsort(-np.abs(values), kind="stable")[:limit]:
        a, b = t[i], k[i]
        v = tris[a, b]
        samples.append({
            "triangle": int(a), "polygon": int(face[a]), "loop": int(loops[a, b]),
            "vertex": int(v), "xyz": p[v].tolist(), "component": float(values[i]),
        })
    return {
        "axis": axis,
        "corners": len(row),
        "unmeasured_corners": len(row) - len(t),
        "max_abs_component": float(np.abs(values).max()) if len(t) else None,
        "samples": samples,
    }


def surfaces(me, p, tris, face, slots, linear, det, limit, open_slots, seam_axis=None):
    # Transform split normals with inverse transpose (row vectors). A mirror
    # reverses the cross product, not the object's authored front side.
    loops = column(me.loop_triangles, "loops", 3)
    cn = column(me.corner_normals, "vector", 3, "f")
    available = len(cn) == len(me.loops) and det != 0
    if available:
        cn = cn @ np.linalg.inv(linear)
        valid = (normalize(cn) > 0) & np.isfinite(cn).all(axis=1)
    a, b, c = p[tris.T]
    geometric = np.cross(b - a, c - a)
    volume = np.einsum("ij,ij->i", a - p[0], geometric) * (np.sign(det) / 6)
    area = normalize(geometric) / 2
    dots = np.full(tris.shape, np.nan)
    if available:
        geometric *= np.sign(det)
        for k, idx in enumerate(loops.T):
            ok = valid[idx] & (area > 0)
            values = np.einsum("ij,ij->i", geometric, cn[idx])
            dots[ok, k] = values[ok]
    for slot in np.unique(slots):
        ids = np.flatnonzero(slots == slot)
        d = dots[ids]
        negative = d < 0
        bad = ids[negative.any(axis=1)]
        finite = np.isfinite(d)
        samples = []
        # Rank by worst dot, then by evaluated triangle index.
        if len(bad):
            mins = np.nanmin(dots[bad], axis=1)
            for t in bad[np.argsort(mins, kind="stable")[:limit]]:
                k = int(np.nanargmin(dots[t]))
                v = tris[t, k]
                samples.append(
                    {
                        "triangle": int(t),
                        "polygon": int(face[t]),
                        "loop": int(loops[t, k]),
                        "vertex": int(v),
                        "xyz": p[v].tolist(),
                        "dot": float(dots[t, k]),
                    }
                )
        closed = slot not in open_slots and det != 0 and np.all(area[ids] > 0)
        report = {
            "slot": int(slot),
            "signed_volume": float(volume[ids].sum()) if closed else None,
            "zero_area_samples": ids[area[ids] == 0][:limit].tolist(),
            "triangles": len(ids),
            "area": float(area[ids].sum()),
            "zero_area": int((area[ids] == 0).sum()),
            "unmeasured_corners": int((~finite).sum()),
            "min_dot": float(np.min(d[finite])) if finite.any() else None,
            "negative_corners": int(negative.sum()),
            "negative_triangles": len(bad),
            "affected_polygons": len(np.unique(face[bad])),
            "affected_area": float(area[bad].sum()),
            "samples": samples,
        }
        if seam_axis:
            report["seam"] = seam_report(p, tris, face, loops, cn, ids, finite, seam_axis, limit)
        yield report


def candidate_pairs(p, tris, method):
    if method == "sweep":
        # Exact AABB overlap also proposes coplanar pairs missed by Blender's
        # triangle overlap test. Quadratic worst case: use on specific objects.
        lo, hi = p[tris].min(axis=1), p[tris].max(axis=1)
        axis = np.ptp(p, axis=0).argmax()
        order = lo[:, axis].argsort(kind="stable")
        end = lo[order, axis].searchsorted(hi[order, axis], side="right")
        for pos, idx in enumerate(order):
            others = order[pos + 1 : end[pos]]
            matches = (hi[others] >= lo[idx]).all(axis=1) & (lo[others] <= hi[idx]).all(axis=1)
            for j in others[matches]:
                yield tuple(sorted((int(idx), int(j))))
        return
    from mathutils.bvhtree import BVHTree

    tree = BVHTree.FromPolygons(p.tolist(), tris.tolist(), all_triangles=True, epsilon=0.0)
    yield from sorted({(min(a, b), max(a, b)) for a, b in tree.overlap(tree) if a != b})


def _screen_pairs(p, tris, method, eps):
    """Stream the same pairs, marking disjoint interiors for the sweep."""
    from itertools import islice

    pairs = candidate_pairs(p, tris, method)
    if method != "sweep":
        yield from ((i, j, False) for i, j in pairs)
        return

    # If all non-shared vertices are strictly on one side of the other
    # face, the intersection cannot extend beyond a shared vertex or edge.
    while batch := list(islice(pairs, 4096)):
        ids = tris[np.asarray(batch)]
        t = p[ids].astype(np.float64, copy=False)
        same = ids[:, 0, :, None] == ids[:, 1, None, :]
        common = np.stack((same.any(2), same.any(1)), axis=1)
        edges = np.roll(t, -1, axis=2) - t
        n = np.cross(edges[:, :, 0], edges[:, :, 1])
        area2 = np.hypot.reduce(n, axis=2)
        longest = np.linalg.norm(edges, axis=3).max(2)
        height = (area2 / np.where(longest > 0, longest, 1)).min(1)
        # Allow for cancellation in skinny triangles. Keep flat, degenerate
        # and marginal pairs on the full path, including repeated indices.
        span = np.ptp(t.reshape(-1, 6, 3), axis=1).max(1)
        ratio = span / np.where(height > 0, height, 1)
        margin = eps + 64 * np.finfo(float).eps * span * (1 + ratio)
        dist = np.einsum("bijk,bik->bij", t - t[:, ::-1, :1], n[:, ::-1])
        bound = margin[:, None, None] * area2[:, ::-1, None]
        one_side = ((dist > bound) | common).all(2) | ((dist < -bound) | common).all(2)
        clear = (height > margin) & (one_side & ~common.all(2)).any(1)
        for (i, j), ok in zip(batch, clear):
            yield i, j, ok


def intersections(p, tris, face, slots, shell, eps, limit, method):
    counts = Counter()
    samples = defaultdict(list)
    shared = Counter()
    for i, j, clear in _screen_pairs(p, tris, method, eps):
        common = len(set(tris[i]).intersection(tris[j]))
        if common and (method == "bvh" or clear):
            shared[common] += 1
            continue
        n = int(slots[i] in shell) + int(slots[j] in shell)
        kind, xyz = ("separate", None) if clear else classify(p[tris[i]], p[tris[j]], eps)
        if common and kind in {"touch", "separate"}:
            shared[common] += 1
            continue
        label = ("surface", "mixed", "shell")[n] + "." + kind
        if common:
            label += f".shared{common}"
        counts[label] += 1
        if len(samples[label]) < limit:
            samples[label].append(
                {
                    "triangles": [i, j],
                    "polygons": face[[i, j]].tolist(),
                    "slots": slots[[i, j]].tolist(),
                    "xyz": xyz,
                }
            )
    return {
        "method": method,
        "shared_vertices_skipped": dict(shared),
        "counts": dict(counts),
        "samples": dict(samples),
    }


def between(a, b, meshes, eps, limit):
    """Refine BVH candidates between two objects, in world space."""
    left, p, ta, fa, sa, shell_a = meshes[a]
    right, q, tb, fb, sb, shell_b = meshes[b]
    counts = Counter()
    samples = defaultdict(list)
    for i, j in sorted(left.overlap(right)):
        kind, xyz = classify(p[ta[i]], q[tb[j]], eps)
        n = int(sa[i] in shell_a) + int(sb[j] in shell_b)
        label = ("surface", "mixed", "shell")[n] + "." + kind
        counts[label] += 1
        if len(samples[label]) < limit:
            samples[label].append({
                "triangles": [i, j], "polygons": [int(fa[i]), int(fb[j])],
                "slots": [int(sa[i]), int(sb[j])], "xyz": xyz,
            })
    return {"objects": [a, b], "method": "bvh", "counts": dict(counts), "samples": dict(samples)}


def measure(ob, graph, args, meshes):
    ev = ob.evaluated_get(graph)
    if not ev.is_evaluated:
        raise ValueError(f"{ob.name}: no evaluated object. Enable viewport evaluation for the object and its collection.")
    me = ev.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
    try:
        if not me or not len(me.polygons):
            if ob.name in meshes:
                raise ValueError(f"{ob.name}: no evaluated faces for pair check")
            return {"skipped": "No evaluated faces"}
        me.calc_loop_triangles()
        world = np.array(ev.matrix_world, dtype=float)
        linear = world[:3, :3]
        det = float(np.linalg.det(linear))
        p = column(me.vertices, "co", 3, "f") @ linear.T + world[:3, 3]
        if not np.isfinite(p).all():
            raise ValueError(f"{ob.name}: non-finite coordinates")
        tris = column(me.loop_triangles, "vertices", 3)
        face = column(me.loop_triangles, "polygon_index")
        slots = column(me.polygons, "material_index")[face]
        names = {i: s.material.name if s.material else None for i, s in enumerate(ev.material_slots)}
        shell = {i for i, name in names.items() if name in args.shell_material}
        if ob.name in meshes:
            from mathutils.bvhtree import BVHTree

            tree = BVHTree.FromPolygons(p.tolist(), tris.tolist(), all_triangles=True, epsilon=0.0)
            meshes[ob.name] = tree, p, tris, face, slots, shell
        topo, open_slots = topology(me, p, args.samples, shell)
        stats = list(
            surfaces(me, p, tris, face, slots, linear, det, args.samples, open_slots, args.seam_axis)
        )
        for item in stats:
            item.update(material=names.get(item["slot"]), shell=item["slot"] in shell)
        diff = [
            m.name
            for m in ob.modifiers
            if m.show_render != m.show_viewport or (m.type == "SUBSURF" and m.levels != m.render_levels)
        ]
        result = {
            "determinant": det,
            "hide_render": ob.hide_render,
            "modifier_differences": diff,
            "custom_normals": me.has_custom_normals,
            "topology": topo,
            "materials": stats,
        }
        if args.self_intersections:
            result["self"] = intersections(
                p, tris, face, slots, shell, args.epsilon, args.samples, args.self_intersections
            )
        return result
    finally:
        ev.to_mesh_clear()


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", required=True, help="Output .json path, relative to project root")
    ap.add_argument(
        "--object", action="append", help="Exact name, repeatable. Default: visible meshes and curves"
    )
    ap.add_argument(
        "--pair", nargs=2, action="append", default=[], metavar=("LEFT", "RIGHT"),
        help="Select and check this pair of objects for BVH intersections. Repeat for additional pairs.",
    )
    ap.add_argument(
        "--shell-material", action="append", default=[], help="Exact outline material name, repeatable"
    )
    ap.add_argument(
        "--self-intersections",
        nargs="?",
        choices=["bvh", "sweep"],
        const="bvh",
        help="Refine per-object BVH candidates or sweep AABBs for coplanar pairs (slow)",
    )
    ap.add_argument(
        "--seam-axis", choices=("x", "y", "z"),
        help="Sample normal components at corners exactly on a world origin plane, e.g. x for X=0",
    )
    ap.add_argument("--epsilon", type=float, default=1e-9, help="Contact tolerance in world Blender units")
    ap.add_argument("--samples", type=int, default=5, help="Example limit per category")
    args = ap.parse_args(argv)
    if any(a == b for a, b in args.pair):
        ap.error("Use two distinct names for --pair, or use --self-intersections.")
    if Path(args.json).suffix.lower() != ".json" or args.samples < 0 or not 0 <= args.epsilon < float("inf"):
        ap.error("Use a .json path, a nonnegative sample count and finite nonnegative epsilon.")
    if np is None:
        ap.error("Use a Blender installation with its bundled NumPy.")
    try:
        import bpy
    except ImportError:
        ap.error("Run bash tools/blender.sh check SCENE.blend --json NEW.json.")
    path = Path(args.json)
    if path.exists() or path.is_symlink():
        ap.error(f"Choose a new report path: {path}")
    ctx = bpy.context
    graph = ctx.evaluated_depsgraph_get()
    meshes = {name: None for pair in args.pair for name in pair}
    selected = set(args.object or []) | meshes.keys()
    objects = {
        o.name: o
        for o in ctx.view_layer.objects
        if o.type in {"MESH", "CURVE", "SURFACE", "FONT", "META"} and (selected or o.visible_get())
    }
    names = sorted(selected or objects)
    if not names or set(names) - objects.keys():
        raise ValueError(f"Empty or unsupported selection: {sorted(set(names) - objects.keys())}")
    result = {key: measure(objects[key], graph, args, meshes) for key in names}
    used = {s["material"] for record in result.values() for s in record.get("materials", [])}
    if not used or set(args.shell_material) - used:
        raise ValueError(f"No faces or unused shell materials: {sorted(set(args.shell_material) - used)}")
    report = {
        "blender": bpy.app.version_string,
        "mode": graph.mode,
        "view_layer": ctx.view_layer.name,
        "instances_not_expanded": sum(1 for item in graph.object_instances if item.is_instance),
        "shell_materials": args.shell_material,
        "frame": ctx.scene.frame_current,
        "scale_length": ctx.scene.unit_settings.scale_length,
        "epsilon": args.epsilon,
        "sample_limit": args.samples,
        "objects": result,
    }
    if args.pair:
        report["pairs"] = [between(a, b, meshes, args.epsilon, args.samples) for a, b in args.pair]
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    # Create a new report atomically. Never follow or overwrite an existing link.
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / "report.json"
        tmp.write_text(data, encoding="utf8")
        os.link(tmp, path)
    print(f"Measured {len(names)} objects: {path}")


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:])
