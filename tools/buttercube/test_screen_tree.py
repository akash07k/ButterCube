import unittest

import screen_tree


class ScreenTreeTest(unittest.TestCase):
    def test_capture_fetches_every_page_and_descendant(self):
        requests = []

        def fetch(window, path, offset, limit):
            self.assertEqual(window, "active")
            self.assertEqual(limit, 100)
            requests.append((path, offset))
            children = {
                "": [("0", 1), ("1", 0)],
                "0": [("0.0", 0)],
            }[path]
            return {
                "windows": [{"id": 7}], "windowId": 7, "path": path,
                "offset": offset, "node": {"text": path}, "totalChildren": len(children),
                "children": [{"path": p, "available": True,
                              "node": {"text": p, "childCount": count}}
                             for p, count in children[offset:offset + 1]],
                "hasMore": offset + 1 < len(children),
                "nextOffset": offset + 1 if offset + 1 < len(children) else None,
            }

        snapshot = screen_tree.capture(fetch)
        self.assertEqual(set(snapshot["nodes"]), {"", "0", "0.0", "1"})
        self.assertEqual(snapshot["windowId"], 7)
        self.assertEqual(requests, [("", 0), ("", 1), ("0", 0)])
        with self.assertRaisesRegex(ValueError, "max_nodes"):
            screen_tree.capture(fetch, max_nodes=2)

    def test_capture_rejects_bad_pagination(self):
        def fetch(window, path, offset, limit):
            return {
                "windows": [], "windowId": 1, "path": path, "offset": offset,
                "node": {}, "totalChildren": 2, "children": [],
                "hasMore": True, "nextOffset": 0,
            }
        with self.assertRaisesRegex(ValueError, "page"):
            screen_tree.capture(fetch)

    def test_capture_fetches_a_wide_tree_once_per_page(self):
        requests = []

        def fetch(window, path, offset, limit):
            requests.append((path, offset))
            children = [
                {"path": str(i), "available": True,
                 "node": {"text": str(i), "childCount": 0}}
                for i in range(offset, min(offset + limit, 201))
            ]
            next_offset = offset + len(children)
            return {
                "windows": [], "windowId": 1, "path": path, "offset": offset,
                "node": {"childCount": 201}, "totalChildren": 201, "children": children,
                "hasMore": next_offset < 201,
                "nextOffset": next_offset if next_offset < 201 else None,
            }

        snapshot = screen_tree.capture(fetch, max_nodes=202)
        self.assertEqual(len(snapshot["nodes"]), 202)
        self.assertEqual(requests, [("", 0), ("", 100), ("", 200)])
        with self.assertRaisesRegex(ValueError, "max_nodes"):
            screen_tree.capture(fetch, max_nodes=201)

    def test_capture_records_unavailable_children_and_rejects_changed_window(self):
        def unavailable(window, path, offset, limit):
            return {
                "windows": [], "windowId": 1, "path": path, "offset": offset,
                "node": {}, "totalChildren": 1,
                "children": [{"path": "0", "available": False}],
                "hasMore": False, "nextOffset": None,
            }
        self.assertEqual(screen_tree.capture(unavailable)["unavailablePaths"], ["0"])
        with self.assertRaisesRegex(ValueError, "max_nodes"):
            screen_tree.capture(unavailable, max_nodes=1)

        def changed(window, path, offset, limit):
            return {
                "windows": [], "windowId": 1 if path == "" else 2, "path": path,
                "offset": offset, "node": {}, "totalChildren": 1 if path == "" else 0,
                "children": [{"path": "0", "available": True, "node": {"childCount": 1}}]
                if path == "" else [],
                "hasMore": False, "nextOffset": None,
            }
        with self.assertRaisesRegex(ValueError, "Window changed"):
            screen_tree.capture(changed)

    def test_capture_rejects_malformed_child_description(self):
        def fetch(window, path, offset, limit):
            return {
                "windows": [], "windowId": 1, "path": path, "offset": offset,
                "node": {}, "totalChildren": 1,
                "children": [{"path": "0", "available": True, "node": {}}],
                "hasMore": False, "nextOffset": None,
            }
        with self.assertRaisesRegex(ValueError, "Invalid tree child"):
            screen_tree.capture(fetch)

    def test_compare_reports_presence_and_node_changes(self):
        def snapshot(nodes, window=1):
            return {"format": screen_tree.FORMAT, "version": 1, "windowId": window,
                    "windows": [], "nodes": nodes, "unavailablePaths": []}
        result = screen_tree.compare(
            snapshot({"": {"text": "old"}, "0": {"id": "removed"}}),
            snapshot({"": {"text": "new", "hint": None}, "1": {"id": "added"}}, 2),
        )
        self.assertTrue(result["windowChanged"])
        self.assertEqual(list(result["added"]), ["1"])
        self.assertEqual(list(result["removed"]), ["0"])
        self.assertEqual(result["changed"][""]["text"]["after"], "new")
        self.assertFalse(result["changed"][""]["hint"]["beforePresent"])
        with self.assertRaisesRegex(ValueError, "snapshot"):
            screen_tree.compare({}, snapshot({}))
        malformed = snapshot({})
        malformed["unavailablePaths"] = [42]
        with self.assertRaisesRegex(ValueError, "snapshot"):
            screen_tree.compare(malformed, snapshot({}))
