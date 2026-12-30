"""Compare saved editions of one episode and record a human's editorial choice.

The original sheet is the candidate, not a restore preview (which can carry
later shots). Current evidence is rechecked by the same planner used in the UI.
No scores, platform decisions, file reads from user fields or content edits.
"""
from __future__ import annotations

from copy import deepcopy
from itertools import zip_longest
import re
from uuid import uuid4

from . import directing, performance, techniques
from .directing import digest, need


ACTIONS = {"selection_decide": "记录选稿"}
DEFAULT_LOCKS = ("shots", "dialogue", "duration", "refs")
LOCKS = (*DEFAULT_LOCKS, "timing", "camera")
_QUERY = {"project", "episode", "reference", "versions", "locks"}
_DECISION = {"winner", "reason", "edits"}
_NOTES = {"checks", "feedbackId", "priority", "decision", "reason", "keep", "fix", "evidence", "target"}
_NOTICE = ("仅比较同集已保存的原稿，按当前资料复核。台词锁核对已标明的对白和说话人。"
           "选中仅表示留作修改依据，剧情、表演与成片仍需导演核验，不切换底稿或平台版本。")


def _options(query, latest):
    versions = query.get("versions", [latest - 1, latest])
    need(isinstance(versions, list) and 2 <= len(versions) <= 3
         and all(type(n) is int and 0 < n <= latest for n in versions)
         and len(versions) == len(set(versions)), "请选择本集两至三份不同的已保存分镜。")
    reference = query.get("reference", min(versions))
    need(type(reference) is int and 0 < reference <= latest, "请选择本集已保存的参照稿。")
    locks = query.get("locks", list(DEFAULT_LOCKS))
    need(isinstance(locks, list) and len(locks) <= len(LOCKS) and all(k in LOCKS for k in locks)
         and len(locks) == len(set(locks)), "请核对选稿时要保留的条件。")
    return dict(versions=list(versions), reference=reference, locks=[k for k in LOCKS if k in locks])


def _finding(kind, code, message, shot=""):
    return dict(kind=kind, code=code, message=message, shot=shot, common=False)


def _inspect(project, episode, saved, pack):
    """Recompute exactly the saved roster against today's matching assets."""
    sheet = directing.sheet_clean(saved["sheet"])
    rows = {r["id"]: r for r in sheet["rows"]}
    roster = {s["id"]: s for s in episode["shots"] if s["id"] != "@unassigned"}
    data = dict(rows=rows, sheet=sheet, seconds=None, clips=0, signature=saved["signature"], findings=[])
    issues = data["findings"]
    missing = [key for key in rows if key not in roster]
    if missing:
        issues.append(_finding("hard", "missing_shots", f"当前项目暂缺 {len(missing)} 镜，请先核对原记录。", missing[0]))
        return data

    ep = {**episode, "shots": [roster[k] for k in rows]}
    # Keep the other episodes' membership intact. A shared version can have
    # valid evidence from another episode, even if it is not visible here.
    episodes = [ep if e["id"] == ep["id"] else e for e in project["episodes"]]
    single = {**project, "episodes": episodes, "plans": {ep["id"]: [saved]}}
    plan = directing.build(single, {"episode": ep["id"]}, pack=pack)
    data.update(seconds=plan["totalSeconds"], clips=len(plan["clips"]), signature=plan["signature"])
    if list(rows) != list(roster):
        issues.append(_finding("watch", "roster", "本稿的镜号或顺序与当前剧集不同。按原稿比较，新增镜头请另核。"))
    if plan["outdated"]:
        issues.append(_finding("hard", "basis", "本稿保存后素材或核对依据有变化，请先复核并另存。"))
    for issue in plan["issues"]:
        code = issue["code"]
        if issue["level"] == "block":
            kind = "hard"
        elif code in {"line_short", "line_timing", "timing_short", "match_missing", "continue_split"}:
            kind = "local"
        else:
            kind = "watch"
        issues.append(_finding(kind, code, issue["message"], issue["shot"]))
    return data


def _speech(row):
    """Preserve the spoken text and voice, independently of timing and listener notes."""
    if not row:
        return []
    turns = [(r["kind"], r["speaker"], r["dialogue"]) for r in row.get("lines", [])]
    if row["dialogue"]:
        name, kind = performance._source(row["speaker"])
        turns.append((kind or "on", name, row["dialogue"]))
    return turns


def _timing(row):
    if not row:
        return None
    windows = [(r["start"], r["end"], r.get("pace")) for r in row.get("lines", [])]
    return row["seconds"], row.get("pace"), windows


def _picture_refs(row, still):
    """Timing hidden by still-image mode cannot decide which still to keep."""
    refs = row.get("refs", [])
    return ([{k: v for k, v in ref.items() if k not in ("start", "end")} for ref in refs]
            if still else refs)


def _changes(before, after, *, content_only=False):
    """Give locators only. Never copy an entire script or the private checklist."""
    changes = []
    a, b = before["rows"], after["rows"]
    for sid in dict.fromkeys([*a, *b]):
        if sid not in a or sid not in b:
            labels = ["新增镜头" if sid in b else "缺少镜头"]
        else:
            labels = [directing.LABELS.get(k, k) for k in dict.fromkeys([*a[sid], *b[sid]])
                      if (not content_only or k not in _NOTES) and a[sid].get(k) != b[sid].get(k)]
        if labels:
            changes.append(dict(shot=sid, fields=labels))
    return changes


def _checks(reference, item, locks):
    """Separate explicit invariants from things that require creative judgment."""
    a, b = reference["sheet"], item["sheet"]
    left, right = reference["rows"], item["rows"]
    still = a["goal"] == "image"
    if still != (b["goal"] == "image"):
        yield _finding("hard", "goal", "画面设计与动态分镜的交付物不同，请分开比较。")
        return
    revised = [label for key, label in (("brief", "创作要求"), ("ratio", "画幅"), ("goal", "交付物"),
                                         ("limit", "片段上限"), ("targetSeconds", "目标全长"))
               if a[key] != b[key] and (not still or key in ("brief", "ratio"))]
    if revised:
        yield _finding("watch", "settings", "与参照稿的" + "、".join(revised) + "不同，请核对是否仍为同一要求。")
    if list(left) != list(right):
        mismatch, (x, y) = next((i, pair) for i, pair in enumerate(zip_longest(left, right)) if pair[0] != pair[1])
        yield _finding("hard" if "shots" in locks else "watch", "shots",
                       f"镜号或顺序从第 {mismatch+1} 镜开始变化。参照稿 {x or '无'}，本稿 {y or '无'}。")
    if not still and "duration" in locks:
        expected = a["targetSeconds"] or reference["seconds"]
        if expected is None:
            yield _finding("hard", "duration", "参照稿的全长未定，请补齐镜长、改选参照稿或取消全长锁定。")
        elif item["seconds"] != expected:
            actual = "未定" if item["seconds"] is None else f'{item["seconds"]} 秒'
            yield _finding("hard", "duration", f"要求全长 {expected} 秒，本稿 {actual}。")
    for sid in dict.fromkeys([*left, *right]):
        x, y = left.get(sid, {}), right.get(sid, {})
        if "refs" in locks:
            if _picture_refs(x, still) != _picture_refs(y, still):
                yield _finding("hard", "refs", "参考图与参照稿不同，请对照版本、用途和顺序。", sid)
            if not still and x.get("media", []) != y.get("media", []):
                yield _finding("hard", "refs", "音视频参考与参照稿不同，请对照版本、用途、顺序及取用范围。", sid)
        if "camera" in locks:
            fields = ("scale",) if still else ("scale", "camera")
            if any(x.get(k) != y.get(k) for k in fields):
                yield _finding("hard", "camera", "景别与参照稿不同。" if still else "景别或运镜与参照稿不同。", sid)
        if still:
            continue
        if "timing" in locks and _timing(x) != _timing(y):
            yield _finding("hard", "timing", "镜长、语速或逐句时窗与参照稿不同。", sid)
        if "dialogue" in locks:
            one, two = _speech(x), _speech(y)
            if one != two:
                index = 1 + next((i for i, pair in enumerate(zip(one, two)) if pair[0] != pair[1]),
                                 min(len(one), len(two)))
                yield _finding("hard", "dialogue", f"第 {index} 句的台词、说话人或声源与参照稿不同。", sid)
            for key, regex in (("sound", performance.QUOTES), ("action", performance.VOICE_START)):
                if x.get(key) != y.get(key) and any(regex.search(row.get(key, "")) for row in (x, y)):
                    yield _finding("watch", "unparsed", "原文含未拆分的引语，请逐句核对说话人与台词。", sid)
                    break


def _candidates(options, inspect):
    reference = inspect(options["reference"])
    reports = []
    for n in options["versions"]:
        item = inspect(n)
        issues = item["findings"] + list(_checks(reference, item, options["locks"]))
        if any(f["code"] == "missing_shots" for f in reference["findings"]):
            issues.append(_finding("hard", "missing_reference", "参照稿中的镜头在当前项目缺失，暂时无法可靠选稿。"))
        groups = {kind: [f for f in issues if f["kind"] == kind] for kind in ("hard", "local", "watch")}
        result = dict(version=n, shots=list(item["rows"]), seconds=item["seconds"], clips=item["clips"],
                      changes=_changes(reference, item), eligible=not groups["hard"], **groups)
        reports.append(result)

    common = []
    for kind in ("hard", "local", "watch"):
        maps = [{(f["code"], f["shot"], f["message"]): f for f in r[kind]} for r in reports]
        for key, f in maps[0].items():
            if all(key in other for other in maps[1:]):
                for other in maps:
                    other[key]["common"] = True
                common.append(f)
    for item in reports:
        item["status"] = ("有硬性冲突" if item["hard"] else "需局部复核" if item["local"]
                          else "请导演复看")
    valid = [r for r in reports if r["eligible"]]
    if not valid:
        return reports, common, [], "各稿都有未解决的硬性问题。可全部退回，核对参照稿、素材与锁定项后再选。"
    if any(f["code"] in {"settings", "roster", "shots", "unparsed"} for r in valid for f in r["watch"]):
        return reports, common, [], "比较条件仍需核对，暂不推荐先后。请确认各稿遵循同一要求。"
    first = [r for r in valid if not any(not f["common"] for f in r["local"])] or valid
    shortlist = [r["version"] for r in first]
    ids = "、".join(f"v{v}" for v in shortlist)
    if len(valid) == 1:
        hint = f"仅 {ids} 未触发硬性问题，先复看这一版的叙事和表演。"
    elif len(first) != len(valid):
        hint = f"先看 {ids}。其他可选稿有需单独复核的接点或时长。"
    else:
        hint = "现有检查不足以分出先后。复看人物动机、视线与反应，判断删掉一镜是否会丢掉关键信息。"
    return reports, common, shortlist, hint


def _review(record, versions):
    """For every requested revision, locate changes without claiming that the fix worked."""
    if not record["edits"]:
        return [], []
    latest = len(versions)
    previous = versions[record["winner"] - 1]["sheet"]
    current = versions[-1]["sheet"]
    a, b = (dict(rows={row["id"]: row for row in s["rows"]}) for s in (previous, current))
    changed = {r["shot"]: r["fields"] for r in _changes(a, b, content_only=True)} if latest > record["latest"] else {}
    requested = {e["shot"] for e in record["edits"]}
    review = []
    for edit in record["edits"]:
        sid = edit["shot"]
        fields = changed.get(sid, [])
        flag = None
        if latest == record["latest"]:
            note = "记录选稿后尚无新稿。"
        elif sid not in b["rows"]:
            note = "新稿中未找到本镜，无法核对。"
        elif fields:
            flag = True
            note = "已改" + "、".join(fields) + "。请对照返修意见复核，字段变化不能证明已修好。"
        else:
            flag = False
            note = "本镜内容与采用稿相同，仅更新备注不算改稿。请核对是否还要修改。"
        review.append(dict(shot=sid, version=latest, priority=edit["priority"], changed=flag,
                           fields=fields, message=note))
    return review, [sid for sid in changed if sid not in requested]


def _sources(project, ep, plans):
    """One reference pack and one assessment per requested version per read."""
    pack, cache = techniques.index(), {}
    # Confirming the same sheet changes the write barrier, not the evidence
    # used to compare the drafts. A new version or a changed input still expires it.
    base = directing._basis(project, ep, [dict(plans[-1], decisions=[])] if plans else [])

    def inspect(n):
        need(type(n) is int and 0 < n <= len(plans), "请先重新核对版本。")
        if n not in cache:
            saved = plans[n - 1]
            need(saved["n"] == n and saved["sheet"]["rows"], "分镜历史不完整，请核对版本。")
            cache[n] = _inspect(project, ep, saved, pack)
        return cache[n]

    def stamp(opts):
        keys = [*opts["versions"], opts["reference"]]
        evidence = [[plans[n-1]["signature"], inspect(n)["signature"]] for n in dict.fromkeys(keys)]
        return digest(["selection", base, project["source"], project["mode"], opts, evidence])

    return inspect, stamp


def _stale(record, latest, stamp):
    if latest != record["latest"]:
        return f"已保存 v{latest}，请重新对照。"
    if stamp(_options(record, latest)) != record["basis"]:
        return "镜头、素材或核对依据已改变，请重新选稿。"
    return ""


def _report(project, query, *, show_history):
    need(isinstance(query, dict) and not set(query) - _QUERY and query.get("project") == project["id"])
    ep = directing._episode(project, query)
    plans = directing._history(project, ep)
    latest = len(plans)
    data = dict(project=project["id"], episode=ep["id"], latest=latest, available=latest >= 2,
                history=[], candidates=[], common=[], shortlist=[], suggestion="", notice=_NOTICE)
    if latest < 2:
        data["notice"] = "请先在本集保存至少两份分镜，再比较候选稿。"
        return data

    options = _options(query, latest)
    records = project.get("selections", {}).get(ep["id"], [])
    inspect, stamp = _sources(project, ep, plans)
    candidates, common, shortlist, suggestion = _candidates(options, inspect)
    basis = stamp(options)
    data.update(**options, candidates=candidates, common=common, shortlist=shortlist, suggestion=suggestion,
                signature=digest([basis, directing._basis(project, ep, plans),
                                  len(records), records[-1]["id"] if records else None]))
    if show_history:
        for i, record in enumerate(reversed(records)):
            why = "已有后续选稿决定。" if i else _stale(record, latest, stamp)
            # Only the most recent decision can direct further edits.
            review, others = ([], []) if i else _review(record, plans)
            history = {k: deepcopy(record[k]) for k in
                       ("id", "at", "latest", "versions", "reference", "locks", "winner", "reason", "edits")}
            data["history"].append(dict(**history, stale=bool(why), staleReason=why,
                                        review=review, otherShots=others))
    else:
        data["basis"] = basis
    return data


def preview(view, query):
    need(isinstance(query, dict) and all(isinstance(query.get(k), str) and query[k] for k in ("project", "episode")),
         "请指定同一项目和剧集。")
    p = next((p for p in view["projects"] if p["id"] == query["project"]), None)
    need(p is not None, "找不到要选稿的项目。")
    args = dict(query)
    focus = args.pop("focus", None)
    need("focus" not in query or isinstance(focus,str) and 0 < len(focus) <= 100, "请选择要对照的镜号。")
    report = _report(p, args, show_history=True)
    if focus and report["available"]:
        # Only the requested shot, from the original roster of each saved version.
        # Changing the viewing position is not a change to the decision criteria.
        plans = directing._history(p, directing._episode(p, args))
        excerpts = []
        for n in dict.fromkeys([*report["versions"], report["reference"]]):
            sheet = plans[n-1]["sheet"]
            row = next((r for r in sheet["rows"] if r["id"] == focus), None)
            fields = ["scale","action","intent","entry","refs"]
            if sheet["goal"] != "image":
                fields.extend(("seconds","camera","sound","dialogue","speaker","listener","lines","pace","exit","media"))
            part = {k:deepcopy(row[k]) for k in fields if k in row} if row else None
            if part and sheet["goal"] == "image":
                for ref in part.get("refs",[]):
                    ref.pop("start",None)
                    ref.pop("end",None)
            excerpts.append(dict(version=n, goal=sheet["goal"], row=part))
        report.update(focus=focus, excerpts=excerpts)
    return report


def for_context(p, episode, shot):
    """Only active, current and shot-specific requests may enter an agent's brief."""
    return _choice(p, episode, shot) if shot else None


def align_plan(plan, choice):
    """Keep confirmation distinct from a decision to use a different draft."""
    if (choice and choice["state"] != "active" and plan and plan.get("stage") in ("review", "handoff")
            and not plan.get("blockers") and not plan.get("writeBlock")):
        plan.update(stage="selection", owner="导演", next=choice["notice"])


def for_plan(project, plan):
    # Only the full local episode view can display all its edits. Keep draft
    # previews, restored versions and the shot-scoped agent view separate.
    if plan["version"] != plan["latest"] or plan["state"] == "unsaved":
        return
    choice = _choice(project, plan["episode"], None)
    if choice:
        plan["selection"] = choice
        align_plan(plan, choice)


def _choice(p, episode, shot):
    records = p.get("selections", {}).get(episode)
    if not records or p["mode"] not in ("production", "explore"):
        return None
    ep = directing._episode(p, {"episode": episode})
    if shot is not None and (shot == "@unassigned" or not any(s["id"] == shot for s in ep["shots"])):
        return None
    record = records[-1]
    plans = directing._history(p, ep)
    current, winner = len(plans), record["winner"]
    edits, review = [], []
    try:
        _, stamp = _sources(p, ep, plans)
        why = _stale(record, current, stamp)
    except ValueError:
        why = "选稿依据暂时不可用。"
    if why:
        previous = f"采用 v{winner}" if winner else "全部退回"
        state, notice = "stale", f"上次{previous}。{why}不要沿用旧意见。"
        if current > record["latest"]:
            changes, _ = _review(record, plans)
            review = [r for r in changes if r["shot"] == shot]
    elif winner is None:
        state, notice = "returned", f"本轮候选稿已全部退回，当前为 v{current}。请先核对选稿理由。"
    elif winner != current:
        state, notice = "earlier", f"导演采用 v{winner}，当前为 v{current}。请先对照版本，勿把旧稿意见套到当前稿。"
    else:
        state, notice = "active", f"本地选稿采用当前 v{winner}，仅作修改依据，不代表成片验收或平台授权。"
        edits = [deepcopy(r) for r in record["edits"] if shot is None or r["shot"] == shot]
        # Keep the author's original order in history. In an assignment, present
        # mandatory notes first, without promoting any note from another shot.
        edits.sort(key=lambda edit: ("must", "normal", "minor").index(edit["priority"]))
    return dict(id=record["id"], winner=winner, latest=record["latest"], current=current,
                state=state, notice=notice, edits=edits, review=review)


def _text(row, key):
    value = directing._str(row, key, 600)
    need(value, "请写明选稿理由，填写返修时请说明依据、保留项和改法。")
    return value


def _decision(x, options, plans):
    need("winner" in x, "请明确选择一份可用稿或全部退回。")
    winner = x["winner"]
    need(winner is None or (type(winner) is int and winner in options["versions"]), "只能采用本次候选稿。")
    shots = {s["id"] for s in plans[winner-1]["sheet"]["rows"]} if winner is not None else set()
    edits = []
    for edit in directing._items(x, "edits", 5):
        need(set(edit) == {"shot", "priority", "keep", "evidence", "fix"}, "请核对返修字段。")
        need(isinstance(edit["shot"], str) and edit["shot"] in shots, "只能给采用稿的镜头写返修意见。")
        need(edit["priority"] in directing.PICKS["priority"], "请选择返修优先级。")
        row = dict(shot=edit["shot"], priority=edit["priority"],
                   **{k: _text(edit, k) for k in ("keep", "evidence", "fix")})
        need(row not in edits, "同一条返修意见请勿重复记录。")
        edits.append(row)
    return dict(winner=winner, reason=_text(x, "reason"), edits=edits)


def write(p, target, action, query, actor, at):
    need(actor == "导演" and action in ACTIONS, "请在本机导演界面选稿。")
    need(isinstance(query, dict) and not set(query) - _QUERY - _DECISION - {"signature"}, "请检查选稿字段。")
    location = {k: query[k] for k in _QUERY if k in query}
    result = _report(directing._project(p), location, show_history=False)
    need(result["available"] and query.get("signature") == result["signature"],
         "候选、约束、素材或选稿记录已变化，请重新对照。")
    ep = directing._episode(p, query)
    plans = directing._history(p, ep)
    options = _options(location, len(plans))
    decision = _decision(query, options, plans)
    winner = decision["winner"]
    need(winner is None or any(r["version"] == winner and r["eligible"] for r in result["candidates"]),
         "这份候选稿仍有硬性问题，请处理后再选。")
    ident = uuid4().hex[:16]
    rec = dict(id=ident, at=at, project=p["id"], episode=ep["id"], latest=len(plans),
               basis=result["basis"], **options, **decision)
    target.setdefault("selections", {}).setdefault(ep["id"], []).append(rec)
    return ident, ep["title"] + (" · 采用 v" + str(winner) if winner else " · 全部退回")


def validate(selections, plans, project_id=None):
    """Restore uses only saved material. Do not inspect current assets or private methods."""
    need(isinstance(selections, dict) and set(selections) <= set(plans))
    seen = set()
    for episode, records in selections.items():
        need(isinstance(records, list))
        previous = 2
        for r in records:
            need(isinstance(r, dict) and set(r) == _QUERY | _DECISION | {"latest", "id", "at", "basis"})
            need(isinstance(r["id"], str) and re.fullmatch("[0-9a-f]{16}", r["id"]) and r["id"] not in seen)
            seen.add(r["id"])
            need(r["episode"] == episode and isinstance(r["project"], str) and r["project"]
                 and (project_id is None or r["project"] == project_id))
            need(isinstance(r["at"], str) and 0 < len(r["at"]) <= 64
                 and isinstance(r["basis"], str) and directing.DIGEST.fullmatch(r["basis"]))
            need(type(r["latest"]) is int and previous <= r["latest"] <= len(plans[episode]))
            previous = r["latest"]
            opts = _options(r, previous)
            clean = {**opts, **_decision(r, opts, plans[episode])}
            need(all(r[k] == v for k, v in clean.items()))
