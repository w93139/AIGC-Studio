"""Where registered versions are shared. A proposed edit cannot replace an asset."""
from __future__ import annotations


def sources(row):
    keys = [r["key"] for r in (*row["refs"], *row.get("media", []))]
    if row["target"] and row["target"] not in keys:
        keys.append(row["target"])
    return keys


def affected(project, episode, sheet):
    """Index other uses of this sheet's materials once, without exposing their notes."""
    index = {key: [] for row in sheet["rows"] for key in sources(row)}
    if not index:
        return index
    jobs = {j["key"]:j for j in project["jobs"]}
    for ep in project["episodes"]:
        versions = project.get("plans", {}).get(ep["id"], [])
        other = sheet if ep is episode else (versions[-1]["sheet"] if versions else {})
        authored = {r["id"]: sources(r) for r in other.get("rows", [])}
        for shot in ep["shots"]:
            sid = shot["id"]
            if sid == "@unassigned":
                continue
            direct = set(authored.get(sid, ()))
            stack = [k for k in shot["jobs"] if jobs.get(k, {}).get("active", True)]
            stack.extend(direct)
            seen = set()
            while stack:
                key = stack.pop()
                if key in seen:
                    continue
                seen.add(key)
                if key in index:
                    index[key].append(dict(episode=ep["id"],shot=sid,planned=key in direct))
                stack.extend(jobs.get(key, {}).get("refs") or ())
    return index
