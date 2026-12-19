# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy"]
# ///
"""Offline numerical controls for evaluated mesh diagnostics."""

from collections import Counter
import itertools
import json
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/strata/tools"))

import geometry

classify = geometry.classify


A = np.array([[0, 0, 0], [4, 0, 0], [0, 4, 0]], dtype=float)
CASES = [
    ("crossing", [[1, 0, -1], [1, 0, 1], [1, 4, 0]]),
    ("crossing", [[1, 1, 0], [1, 2, 1], [1, 2, -1]]),
    ("touch", [[1, 1, 0], [1, 2, 1], [2, 1, 2]]),
    ("touch", [[0, 1, -1], [0, 1, 1], [0, 2, 0]]),
    ("touch", [[1, 1, 0], [1, 2, 0], [2, 2, 1]]),
    ("touch", [[0, 0, 0], [1, -1, 0], [3, -2, 0]]),
    ("touch", [[0, 0, 0], [0, 1, 0], [-3, -2, 0]]),
    ("coplanar", [[1, 1, 0], [2, 1, 0], [1, 2, 0]]),
    ("coplanar", [[-2, 1, 0], [4, 1, 0], [5, 3, 0]]),
    ("coplanar", A),
    ("separate", [[3, 3, -1], [3, 3, 1], [3, 4, 0]]),
    ("separate", [[3, 3, 0], [3, 4, 0], [4, 4, 0]]),
    ("separate", [[1, 0, 1], [1, 0, 2], [1, 4, 2]]),
    ("uncertain", [[1, 1, 0], [1, 2, 0], [1, 3, 0]]),
    ("uncertain", [[1, 2, 0], [1, 2, 0], [1, 2, 0]]),
]


class TestContact(unittest.TestCase):
    def test_geometry(self):
        q, _ = np.linalg.qr(np.random.default_rng(780).normal(size=(3, 3)))
        transforms = [(np.eye(3), 1), (q, 1e-5), (q, 1e5)]
        for expected, tri in CASES:
            for matrix, scale in transforms:
                a, b = (np.stack((A, tri)) @ matrix + [11, -2, 9]) * scale
                eps = 1e-9 * scale
                for order in itertools.permutations(range(3)):
                    rotated = b[list(order)]
                    for x, y in ((a, rotated), (rotated, a)):
                        with self.subTest(expected=expected, other=tri, scale=scale, order=order):
                            kind, p = classify(x, y, eps)
                            self.assertEqual(kind, expected)
                            if kind in ("separate", "uncertain"):
                                self.assertIsNone(p)
                                continue
                            self.assertEqual(len(p), 3)
                            for t in x, y:
                                edges = (t[1:] - t[0]).T
                                s = np.linalg.lstsq(edges, p - t[0], rcond=None)[0]
                                self.assertLessEqual(np.linalg.norm(edges @ s + t[0] - p), eps)
                                self.assertGreaterEqual(min(*s, 1 - s.sum()), -1e-9)

    def test_boundary_graph(self):
        rings, irregular = geometry.boundary_summary(
            np.array([[0, 1], [1, 2], [2, 0], [3, 4], [4, 5], [5, 3], [3, 6]])
        )
        self.assertEqual((rings, irregular), ([3], 2))

    def test_sweep(self):
        rng = np.random.default_rng(192)
        points = rng.normal(size=(120, 3))
        tris = np.arange(len(points)).reshape(-1, 3)
        lo, hi = points[tris].min(axis=1), points[tris].max(axis=1)
        want = {
            (i, j)
            for i, j in itertools.combinations(range(len(tris)), 2)
            if (hi[i] >= lo[j]).all() and (hi[j] >= lo[i]).all()
        }
        pairs = list(geometry.candidate_pairs(points, tris, "sweep"))
        self.assertEqual(set(pairs), want)
        self.assertEqual(len(pairs), len(want))

    def test_thin_shared_vertex(self):
        # Cyclic reindexing must not hide a piercing at a narrow tip. The
        # matrix represents a rotation rounded to Blender's storage precision.
        q = (np.array([[-87, 54, 94], [86, -39, 102], [66, 122, -9]], dtype="f") / 139).astype(float)
        for width, end in [(1 / 512, 1), (1 / 65536, 0.8)]:
            for y, hits in [(0.625 * width, {"surface.crossing.shared1": 1}), (-width, {})]:
                p = np.array([[0, 0, 0], [1, 0, 0], [end, width, 0], [1.25, y, -0.5], [1.25, y, 0.5]]) @ q
                for order in itertools.permutations(range(3)):
                    pair = np.array([order, (0, 3, 4)])
                    r = geometry.intersections(p, pair, np.arange(2), np.zeros(2), set(), 1e-9, 1, "sweep")
                    self.assertEqual(r["counts"], hits)

            c = np.array([[0, 0, 0], [1, 0, 0], [0.75, width, 0]]) @ q
            d = np.array([[1, 0, 0], [0, 0, 0], [0.625, width / 2, 0]]) @ q
            self.assertEqual(classify(c, d, 1e-9)[0], "coplanar")

    def test_shallow_intersection(self):
        # The planes meet on the x axis. Nearby vertices above the axis
        # do not prove overlap. The intervals first meet when x = 2*y.
        eps = 1e-9
        for y in (0.25, 1e-6):
            for factor, expected in [(1, "touch"), (2, "touch"), (3, "crossing")]:
                a = np.array([[-2.0, -1, 0], [factor * y, y, 0], [-2, 1, 0]])
                b = a * [-1, 1, 1]
                b[:, 2] = 2 * eps * b[:, 1]
                k, p = classify(a, b, eps)
                self.assertEqual(k, expected)
                if k == "crossing":
                    np.testing.assert_allclose(p, [0, 0, 0], atol=eps)

    def test_sweep_screen(self):
        # Compare all labels against the full classifier on a mesh with
        # intersections, adjacent faces, coincident faces and degeneracies.
        points = np.random.default_rng(397).normal(size=(34, 3))
        tris = np.array([[i, i + 1, i + 2] for i in range(32)] + [[0, 2, 1], [3, 3, 4]])
        expected, skipped = Counter(), Counter()
        for i, j in geometry.candidate_pairs(points, tris, "sweep"):
            shared = len(set(tris[i]).intersection(tris[j]))
            kind, _ = classify(points[tris[i]], points[tris[j]], 1e-9)
            if shared and kind in ("separate", "touch"):
                skipped[shared] += 1
            else:
                expected["surface." + kind + (f".shared{shared}" if shared else "")] += 1
        report = geometry.intersections(
            points, tris, np.arange(len(tris)), np.zeros(len(tris)), set(), 1e-9, 0, "sweep"
        )
        self.assertEqual(report["counts"], expected)
        self.assertEqual(report["shared_vertices_skipped"], skipped)
        # The squared area can underflow even when edge lengths are resolved.
        scale = 1.25 * 2.0**-269
        points = np.vstack(([0, 0, 0], np.eye(3))) * scale
        report = geometry.intersections(
            points, np.array([[0, 1, 2], [0, 1, 3]]), np.arange(2), np.arange(2), {1}, 0.75 * scale, 1, "sweep"
        )
        self.assertEqual(report["counts"], {"mixed.uncertain.shared2": 1})

    def test_seam(self):
        p = np.array([[0, 0, 1], [1, 0, 0], [1, 1e-12, 1], [0, 1, 1]])
        t = np.array([[0, 1, 2], [1, 2, 3]])
        loops = np.arange(6).reshape(2, 3)
        cn = np.eye(3)[[0, 0, 0, 1, 0, 2]]
        valid = np.array([[True, True, True], [True, True, False]])
        args = p, t, np.array([4, 9]), loops, cn, np.array([1, 0]), valid[::-1]
        y = geometry.seam_report(*args, "y", 1)
        self.assertEqual((y["corners"], y["max_abs_component"]), (3, 1))
        self.assertEqual(y["samples"], [{
            "triangle": 1, "polygon": 9, "loop": 3, "vertex": 1,
            "xyz": [1, 0, 0], "component": 1.0,
        }])
        x = geometry.seam_report(*args, "x", 0)
        self.assertEqual((x["corners"], x["unmeasured_corners"], x["samples"]), (2, 1, []))
        z = geometry.seam_report(*args, "z", 0)
        self.assertEqual((z["corners"], z["max_abs_component"]), (2, 0))

    def test_tolerance(self):
        eps = 1e-7
        self.assertEqual(classify(A, A + [0, 0, eps / 2], eps)[0], "touch")
        self.assertEqual(classify(A, A + [0, 0, 2 * eps], eps)[0], "separate")
        self.assertEqual(classify(A, A * [1, 1e-10, 1], eps)[0], "uncertain")
        self.assertEqual(classify(A, A * np.nan, eps)[0], "uncertain")
        # A short interior segment can fall inside the contact tolerance.
        b = np.array([[1, -1, -1], [1, -1, 1], [1, 1e-9, 0]])
        self.assertEqual(classify(A, b, 1e-9)[0], "touch")
        self.assertEqual(classify(A, b, 0)[0], "crossing")
        b[2, 1] = -1e-9
        tris = np.arange(6).reshape(2, 3)
        self.assertEqual(list(geometry.candidate_pairs(np.vstack((A, b)), tris, "sweep")), [])
        with self.assertRaises(ValueError):
            classify(A, A, -eps)


def check_report(path):
    report = json.loads(Path(path).read_text())
    o = report["objects"]
    assert report["mode"] == "VIEWPORT"
    assert "Hidden" not in o and "Disabled" not in o and o["RenderHidden"]["hide_render"]
    assert o["Evaluated"]["modifier_differences"] == ["Repeat"]
    assert o["Evaluated"]["materials"][0]["triangles"] == 2
    assert o["Closed"]["materials"][0]["signed_volume"] == 16
    assert o["Inward"]["materials"][0]["signed_volume"] == -16
    assert o["Closed"]["materials"][0]["negative_triangles"] == 0
    assert o["Closed"]["determinant"] == -6
    oblique = o["Oblique"]["materials"][0]
    if path.stem == "sweep":
        plane = oblique["seam"]
        assert plane["axis"] == "x" and plane["corners"] == 1
        assert plane["samples"][0]["xyz"] == [0, 0, 0]
        assert abs(plane["max_abs_component"] - np.cos(0.37) / np.sqrt(5)) < 0.0003
        cut = o["Singular"]["materials"][0]["seam"]
        assert cut["corners"] == cut["unmeasured_corners"] == 2
        assert cut["max_abs_component"] is None and not cut["samples"]
        assert o["Custom"]["materials"][0]["seam"]["corners"] == 0
    else:
        assert "seam" not in oblique
    assert oblique["negative_corners"] == 3
    assert abs(oblique["min_dot"] + 7 / np.sqrt(85)) < 0.0003
    custom = o["Custom"]["materials"][0]
    assert custom["negative_corners"] == custom["negative_triangles"] == 1
    assert custom["area"] == custom["affected_area"] == 16
    assert custom["samples"][0]["xyz"] == [3, 4, 5]
    assert custom["samples"][0]["dot"] < -0.99
    assert o["Flat"]["materials"][0]["zero_area"] == 1
    assert o["Singular"]["materials"][0]["unmeasured_corners"] == 3
    assert o["Singular"]["materials"][0]["min_dot"] is None
    assert o["Fan"]["topology"]["multi_face"] == 1
    assert o["Conflict"]["topology"]["winding_conflict"] == 1
    assert o["Open"]["topology"]["boundary_ring_sizes"] == [4]
    assert o["Open"]["materials"][0]["signed_volume"] is None
    assert o["Layer0"]["topology"]["boundary_ring_sizes"] == [3, 3]
    assert o["Layer1"]["topology"]["boundary"] == 0
    for key in ["Layer0", "Layer1"]:
        for side in ["shell", "surface"]:
            assert o[key]["topology"][side]["boundary_ring_sizes"] == [3]
    for key in ["Separate", "Open", "Closed"]:
        assert not o[key]["self"]["counts"]
    for key, kind in [
        ("Mixed", "mixed.crossing"),
        ("Shell", "shell.crossing"),
        ("Self", "surface.crossing"),
        ("Touch", "surface.touch"),
    ]:
        assert o[key]["self"]["counts"] == {kind: 1}, key
        pair = o[key]["self"]["samples"][kind][0]
        assert pair["triangles"] == pair["polygons"] == [0, 1] and len(pair["xyz"]) == 3
    if o["Self"]["self"]["method"] == "sweep":
        assert o["Coplanar"]["self"]["counts"] == {"surface.coplanar": 1}
        assert o["Fold"]["self"]["counts"] == {"surface.coplanar.shared2": 1}
        assert o["Spike"]["self"]["counts"] == {"surface.crossing.shared1": 1}
    assert o["Self"]["self"]["method"] == path.stem


if __name__ == "__main__":
    if sys.argv[1:2] == ["--reports"]:
        folder = Path(sys.argv[2])
        single = json.loads((folder / "one.json").read_text())["objects"]
        assert list(single) == ["Custom"] and "self" not in single["Custom"]
        assert single["Custom"]["materials"][0]["samples"] == []
        hidden = json.loads((folder / "hidden.json").read_text())["objects"]
        assert list(hidden) == ["Hidden"] and hidden["Hidden"]["materials"][0]["triangles"] == 2
        pairs = json.loads((folder / "pairs.json").read_text())
        assert set(pairs["objects"]) == {"Base", "Upper", "Far"}
        a, b, far = pairs["pairs"]
        assert a["objects"] == b["objects"][::-1] == ["Base", "Upper"]
        assert a["counts"] == b["counts"] == {"mixed.crossing": 1}
        assert not far["counts"]
        np.testing.assert_allclose(a["samples"]["mixed.crossing"][0]["xyz"], [4, 1.5, 0])
        for method in ("bvh", "sweep"):
            check_report(folder / f"{method}.json")
    else:
        unittest.main()
