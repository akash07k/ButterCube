"""Collect and compare ButterCube accessibility tree snapshots."""

from collections import deque

FORMAT = "buttercube-screen-tree"
VERSION = 1
PAGE_SIZE = 100


def capture(fetch, window="active", max_nodes=10000):
    """Fetch a bounded, non-atomic snapshot using the paginated tree operation."""
    if max_nodes < 1:
        raise ValueError("max_nodes must be positive")
    pending = deque([""])
    nodes = {}
    unavailable = []
    windows = None
    window_id = None
    while pending:
        path = pending.popleft()
        offset = 0
        expected_total = None
        while True:
            page = fetch(window, path, offset, PAGE_SIZE)
            if windows is None:
                windows = page["windows"]
                window_id = page["windowId"]
            if page["windowId"] != window_id:
                raise ValueError("Window changed during capture; retry the snapshot")
            if page["path"] != path or page["offset"] != offset:
                raise ValueError("Unexpected tree page")
            total = page["totalChildren"]
            if expected_total is None:
                expected_total = total
                nodes[path] = page["node"]
            elif total != expected_total:
                raise ValueError("Children changed during capture; retry the snapshot")
            children = page["children"]
            if offset + len(children) > total:
                raise ValueError("Invalid tree page length")
            for index, child in enumerate(children, start=offset):
                child_path = f"{path}.{index}" if path else str(index)
                if child["path"] != child_path:
                    raise ValueError("Unexpected child path")
                if len(nodes) + len(unavailable) >= max_nodes:
                    raise ValueError("Snapshot exceeds max_nodes")
                if child["available"]:
                    node = child.get("node")
                    if (not isinstance(node, dict) or type(node.get("childCount")) is not int
                            or node["childCount"] < 0):
                        raise ValueError("Invalid tree child")
                    nodes[child_path] = node
                    if node["childCount"]:
                        pending.append(child_path)
                else:
                    unavailable.append(child_path)
            next_offset = page["nextOffset"]
            if not page["hasMore"]:
                if next_offset is not None or offset + len(children) != total:
                    raise ValueError("Incomplete tree page")
                break
            if not children or next_offset != offset + len(children) or next_offset >= total:
                raise ValueError("Invalid next tree page")
            offset = next_offset
    return {
        "format": FORMAT,
        "version": VERSION,
        "windowId": window_id,
        "windows": windows,
        "nodes": nodes,
        "unavailablePaths": unavailable,
    }


def compare(before, after):
    """Compare nodes by child path, not by an assumed stable node identity."""
    for snapshot in (before, after):
        if (not isinstance(snapshot, dict) or snapshot.get("format") != FORMAT
                or type(snapshot.get("version")) is not int
                or snapshot["version"] != VERSION
                or type(snapshot.get("windowId")) is not int
                or not isinstance(snapshot.get("windows"), list)
                or not isinstance(snapshot.get("nodes"), dict)
                or not isinstance(snapshot.get("unavailablePaths"), list)
                or not all(isinstance(path, str) for path in snapshot["unavailablePaths"])
                or not all(isinstance(path, str) and isinstance(node, dict)
                           for path, node in snapshot["nodes"].items())):
            raise ValueError("Invalid or unsupported screen tree snapshot")
    old, new = before["nodes"], after["nodes"]
    added = {path: new[path] for path in sorted(new.keys() - old.keys())}
    removed = {path: old[path] for path in sorted(old.keys() - new.keys())}
    changed = {}
    for path in sorted(old.keys() & new.keys()):
        differences = {}
        for key in sorted(old[path].keys() | new[path].keys()):
            if key not in old[path] or key not in new[path] or old[path][key] != new[path][key]:
                differences[key] = {
                    "beforePresent": key in old[path],
                    "before": old[path].get(key),
                    "afterPresent": key in new[path],
                    "after": new[path].get(key),
                }
        if differences:
            changed[path] = differences
    return {
        "windowChanged": before.get("windowId") != after.get("windowId"),
        "added": added,
        "removed": removed,
        "changed": changed,
        "beforeUnavailablePaths": before["unavailablePaths"],
        "afterUnavailablePaths": after["unavailablePaths"],
    }
