"""A private GitHub repository containing exactly one authenticated ciphertext."""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess

from .vault import Remote, check, compact, MAX_PACKAGE, REMOTE_FILE, OID

PRIVATE_NAME = "AIGC-Studio-Private"


def api(path, *, request=None):
    # No shell, token, plaintext, or raw error/log output. gh resolves its own sign-in.
    args = ["gh", "api", "--hostname", "github.com", path]
    if request is not None:
        args.extend(["--method", "PUT", "--input", "-"])
    env = {**os.environ, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1",
           "GH_PAGER": "cat", "NO_COLOR": "1"}
    env.pop("GH_DEBUG", None)
    try:
        proc = subprocess.run(args, input=compact(request) if request is not None else b"",
                              capture_output=True, timeout=90, env=env)
    except FileNotFoundError:
        raise ValueError("请先安装 GitHub CLI 并使用 gh auth login 登录自己的账号。") from None
    except (subprocess.TimeoutExpired, OSError):
        raise ValueError("请求未完成，远端可能已写入。请用 status 先核对结果。") from None
    if proc.returncode:
        if b"409" in proc.stderr or b"422" in proc.stderr:
            raise ValueError("远端已变化或写入冲突。请先检查状态，恢复到新目录对照。")
        raise ValueError("GitHub 请求未完成。请核对登录、网络和私库权限，先查状态再重试。")
    try:
        return json.loads(proc.stdout)
    except (ValueError, RecursionError):
        raise ValueError("GitHub 返回内容不完整，请检查同步状态。") from None


def identity():
    user = api("user")
    login = user.get("login", "")
    check(isinstance(login, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", login),
          "无法确认 GitHub 登录账号。")
    check(type(user.get("id")) is int and user["id"] > 0, "无法确认 GitHub 用户编号。")
    return login, user["id"]


def account():
    return identity()[0]


class PrivateGitHub:
    def __init__(self, owner):
        check(isinstance(owner, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", owner),
              "请提供自己的 GitHub 用户名。")
        self.owner = owner
        self.name = owner + "/" + PRIVATE_NAME
        self.root = "repos/" + self.name

    def guard(self):
        login, owner_id = identity()
        check(login == self.owner, "GitHub 登录账号与指定的所有者不一致。")
        repo = api(self.root)
        check(repo.get("full_name") == self.name and repo.get("owner", {}).get("login") == self.owner
              and repo.get("owner", {}).get("id") == owner_id and not repo.get("fork")
              and repo.get("private") is True and repo.get("visibility") == "private"
              and repo.get("default_branch") == "main" and not repo.get("archived")
              and repo.get("permissions", {}).get("push") is True and type(repo.get("id")) is int,
              "仅允许本人拥有、可写、默认分支为 main 的指定私库。已停止。")
        self.owner_id = owner_id
        return repo["id"]

    def head(self):
        repo_id = self.guard()
        branches = api(self.root + "/branches?per_page=2")
        if branches == []:
            return repo_id, None
        check(isinstance(branches, list) and len(branches) == 1 and branches[0].get("name") == "main",
              "私库存在其他分支，请先核对用途。")
        commit = branches[0].get("commit", {}).get("sha", "")
        check(OID.fullmatch(commit), "无法核对远端提交。")
        obj = api(self.root + "/git/commits/" + commit)
        tree_id = obj.get("tree", {}).get("sha", "")
        check(obj.get("sha") == commit and OID.fullmatch(tree_id), "无法核对远端目录。")
        tree = api(self.root + "/git/trees/" + tree_id)
        files = tree.get("tree")
        check(tree.get("sha") == tree_id and tree.get("truncated") is False
              and isinstance(files, list) and len(files) == 1,
              "私库应仅包含一个加密包，已停止。")
        item = files[0]
        check(item.get("type") == "blob" and item.get("mode") == "100644"
              and item.get("path") == REMOTE_FILE and OID.fullmatch(item.get("sha", ""))
              and type(item.get("size")) is int and 0 < item["size"] <= MAX_PACKAGE,
              "私库文件名、类型或大小不符合要求。")
        return repo_id, item["sha"]

    def read(self):
        repo_id, sha = self.head()
        if sha is None:
            return Remote(self.name, repo_id, None, None)
        obj = api(self.root + "/git/blobs/" + sha)
        check(obj.get("sha") == sha and obj.get("encoding") == "base64", "未能核实远端文件。")
        try:
            token = base64.b64decode("".join(obj["content"].split()), validate=True)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ValueError("私库返回的文件格式不正确。") from None
        check(len(token) == obj.get("size") and len(token) <= MAX_PACKAGE, "远端包大小不匹配。")
        return Remote(self.name, repo_id, sha, token)

    def put(self, expected, encrypted):
        check(expected.name == self.name and self.head() == (expected.repo_id, expected.sha),
              "远端在确认期间发生变化，停止上传。")
        author = {"name": self.owner,
                  "email": f"{self.owner_id}+{self.owner}@users.noreply.github.com"}
        payload = {"message": "Sync encrypted workspace", "branch": "main",
                   "author": author, "committer": author,
                   "content": base64.b64encode(encrypted).decode("ascii")}
        if expected.sha:
            payload["sha"] = expected.sha
        result = api(self.root + "/contents/" + REMOTE_FILE, request=payload)
        check((result.get("content") or {}).get("path") == REMOTE_FILE,
              "无法确认上传结果，请先检查状态。")
