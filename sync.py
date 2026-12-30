#!/usr/bin/env python3
"""Explicit, user-run GitHub transfer. Separate from app.py and the Web service."""
from __future__ import annotations

import argparse
from datetime import datetime
import getpass
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import sys
import warnings

try:
    from studio import vault
    from studio.github_sync import account, PrivateGitHub
except ImportError:
    sys.exit("加密换机需可选依赖 cryptography。请按《加密换机.md》在独立环境中安装。")

ROOT = Path(__file__).resolve().parent
DEFAULT_KEY = ROOT.parent / ".aigc-studio-keys" / "studio.key"


def interactive():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("请在你自己的交互终端运行。不要把密钥或 API 值发到对话里。")


def ask(prompt):
    interactive()
    return input(prompt + " [y/N] ").strip().lower() == "y"


def get_value():
    interactive()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            a = getpass.getpass("输入 API 值（不显示） ")
            b = getpass.getpass("再次输入 ")
        except getpass.GetPassWarning:
            raise ValueError("终端不支持隐藏输入，已停止。") from None
    vault.check(a and a == b and a.strip() == a, "两次输入不符、为空或有首尾空格。")
    return a


def key_import(src, target):
    src = vault.plain_path(Path(src).expanduser())
    # The source may have just arrived on removable media. Enforce permissions there too.
    vault.cipher(src)
    vault.write_local(target, vault.read_local(src, 128, True), create=True)
    return "已导入恢复密钥，未上传。"


def copy_secret(name, directory, box):
    """Opt-in, local macOS clipboard only. No values on stdout or the command line."""
    vault.check(sys.platform == "darwin", "复制凭据仅支持 macOS。")
    items = vault.credentials(directory, box)
    vault.check(name in items, "未找到此名称。")
    print("系统剪贴板可能被通用剪贴板、历史工具或其他应用读取。")
    vault.check(ask("确认临时复制此值？请在使用后清除剪贴板和历史。"), "已取消。")
    try:
        subprocess.run(["/usr/bin/pbcopy"], input=items[name].encode("utf-8"),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=8)
    except (subprocess.SubprocessError, OSError):
        raise ValueError("复制未完成。请在本机交互终端重试。") from None
    return "已复制。粘贴到可信应用后，请立即清除剪贴板和历史。"


def folder_input(prompt):
    value = input(prompt).strip()
    vault.check(value not in {"", "0"}, "已取消。")
    # Accept a path pasted as text or shell-escaped by Finder drag and drop.
    if value[0] in {"'", '"'} or ("\\" in value and not Path(value).exists()):
        try:
            parts = shlex.split(value)
        except ValueError:
            raise ValueError("请重新拖入一个文件或文件夹，检查路径中的引号。") from None
        vault.check(len(parts) == 1 and parts[0].strip(), "只接受一个路径。")
        value = parts[0]
    return vault.plain_path(Path(value).expanduser().absolute())


def execute(args):
    action = args.action
    key, folder = vault.plain_path(args.key), vault.plain_path(args.data)
    resolved_key = key.resolve()
    vault.check(not resolved_key.is_relative_to(ROOT) and not resolved_key.is_relative_to(folder.resolve()),
                "请把恢复密钥放在仓库和工作台数据目录以外。")
    if action == "keygen":
        vault.check(not (folder / vault.RECEIPT).exists() and not (folder / vault.TOKEN_FILE).exists(),
                    "此工作台已有同步历史或凭据，请找回原恢复密钥。")
        vault.make_key(key)
        return ("已生成独立恢复密钥。请把这个文件另存到受保护的离线位置或密码管理器。\n"
                f"{key}\n遗失后无法解密。不要发送给任何人，也不要放进 Git。")
    if action == "import-key":
        return key_import(args.file, key)
    if action in ("library-export", "library-restore"):
        from studio import library_transfer
        transfer = library_transfer.export_library if action == "library-export" else library_transfer.restore_library
        package = vault.plain_path(args.file.expanduser())
        vault.check(not package.resolve().is_relative_to(folder.resolve()), "离线资料包需放在工作台数据目录以外。")
        return transfer(args.library, package, key)
    box = vault.cipher(key)
    if action == "secret-copy":
        return copy_secret(args.name, folder, box)
    if action == "secret-list":
        items = vault.credentials(folder, box)
        return "已加密保存的名称\n" + ("\n".join(sorted(items)) or "无")
    if action in ("secret-set", "secret-delete"):
        name = args.name
        vault.check(vault.NAME.fullmatch(name), "请提供英文名称，如 IMAGE_API_KEY。")
        if name in vault.credentials(folder, box):
            vault.check(ask("确认要更新或删除同名本机凭据？"), "已取消。")
        vault.edit_key(folder, box, name, get_value() if action == "secret-set" else None)
        return "已更新本机凭据保险箱。尚未同步，不会自动用于模型。"
    remote = PrivateGitHub(args.owner or account())
    if action == "push":
        def confirm(name, size, count):
            print(f"目标 {name} · 私库 · {size} 字节密文 · {count} 项手动录入的凭据")
            print("包括工作台记录、私有文档、批注及审计。请确认已独立保管恢复密钥。")
            return args.yes or ask("确认上传此加密快照？")
        return vault.push(remote, folder, box, confirm)
    if action == "pull":
        return vault.pull(remote, folder, box) + "\n" + str(folder)
    if action == "status":
        return remote.name + " · " + vault.status(remote, folder, box)
    raise ValueError("未知操作。")


def menu_library(args, exporting):
    library = ROOT / "local"
    print("个人方法与专项", library)
    print("仅在本机处理两份资料索引。请将资料包和原恢复密钥分开保管。")
    if exporting:
        destination = folder_input("将项目外的保存文件夹拖入此处，回车导出（0 取消） ")
        vault.check(destination.is_dir(), "请选择已存在的保存文件夹。")
        package = destination / datetime.now().strftime("AIGC-Studio-Library-%Y%m%d-%H%M%S.fernet")
    else:
        vault.check(not library.is_symlink() and (not library.exists() or
                    (library.is_dir() and not any(library.iterdir()))),
                    "本机已有资料或目标不可用。请保留原目录，在新副本中恢复。")
        package = folder_input("将离线资料包 .fernet 拖入此处，回车恢复（0 取消） ")
    options = argparse.Namespace(action="library-export" if exporting else "library-restore",
                                 data=args.data, key=args.key, library=library, file=package)
    print(execute(options))
    if exporting:
        print("离线资料包", package)
    else:
        print("请重新打开分镜编排中的“专项核对”，查看本镜方法。")


def menu(args):
    interactive()
    while True:
        print("\nAIGC Studio · 加密换机\n当前数据目录", args.data)
        print("恢复密钥", "已找到" if args.key.is_file() else "未找到", "·", args.key)
        print("1  检查同步状态        2  加密并上传        3  恢复到空目录")
        print("4  首次生成恢复密钥    5  导入原恢复密钥    6  录入 API 值")
        print("7  列出凭据名称        8  删除本机凭据      9  切换数据目录")
        print("10 复制一项凭据        11 在 Finder 定位密钥")
        print("12 导出离线资料包      13 恢复离线资料包     0  退出")
        code = input("选择操作 ").strip()
        if code in {"0", ""}:
            return
        try:
            if code in {"12", "13"}:
                menu_library(args, code == "12")
                continue
            if code == "11":
                vault.check(sys.platform == "darwin" and args.key.is_file(),
                            "只能在 Mac 上定位已有的恢复密钥。")
                vault.plain_path(args.key)
                result = subprocess.run(["/usr/bin/open", "-R", str(args.key)],
                                        capture_output=True, check=False)
                vault.check(result.returncode == 0, "无法定位。请核对上方密钥路径。")
                continue
            if code == "9":
                args.data = folder_input("输入工作台目录路径 ")
                continue
            choices = {"1": "status", "2": "push", "3": "pull", "4": "keygen",
                       "5": "import-key", "6": "secret-set", "7": "secret-list", "8": "secret-delete",
                       "10": "secret-copy"}
            vault.check(code in choices, "请选择菜单中的编号。")
            args.action = choices[code]
            if code == "4":
                vault.check(ask("仅第一次设置才生成新密钥。已有备份请选 5。确认首次生成？"), "已取消。")
            if code == "5":
                args.file = folder_input("把原 studio.key 文件拖入此窗口并回车（请勿粘贴内容） ")
            if code in {"6", "8", "10"}:
                args.name = input("凭据名称（例如 IMAGE_API_KEY） ").strip()
            if code in {"1", "2", "3"}:
                print("期望账号", args.owner or account())
            if code == "3" and args.data.exists() and any(args.data.iterdir()):
                print("已有数据将保留。请选择全新位置，或输入 0 取消。")
                args.data = folder_input("新目录名称或路径 ")
            print(execute(args))
            if code == "3" and args.data != ROOT / "data":
                print("新目录已选中，退出菜单后可用以下命令单独查看")
                print("python3 -B app.py --data", shlex.quote(str(args.data)), "serve --port 0 --open")
        except (OSError, sqlite3.Error, ValueError) as error:
            print("未完成 ·", error)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="AIGC Studio · 手动加密同步，不接触生产平台")
    parser.add_argument("--data", type=Path, default=ROOT / "data", help="工作台目录，恢复时要求为空")
    parser.add_argument("--key", type=Path, default=DEFAULT_KEY, help="独立保管的恢复密钥文件")
    parser.add_argument("--owner", help="期望的 GitHub 用户名，未指定时使用已登录账号")
    parser.set_defaults(yes=False)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("menu", "keygen", "status", "pull", "secret-list"):
        sub.add_parser(action)
    sub.add_parser("import-key").add_argument("file", type=Path)
    for action, help_text in (("library-export", "离线加密两份本机资料索引"),
                              ("library-restore", "离线恢复资料到新目录或空目录")):
        transfer = sub.add_parser(action, help=help_text)
        transfer.add_argument("file", type=Path, help="仓库外的独立资料包路径，以 .fernet 结尾")
        transfer.add_argument("--library", type=Path, default=ROOT / "local", help="资料目录，默认项目下的 local")
    push = sub.add_parser("push")
    push.add_argument("--yes", action="store_true", help="用于已明确授权的上传，须同时提供 --owner")
    for action in ("secret-set", "secret-delete", "secret-copy"):
        sub.add_parser(action).add_argument("name")
    args = parser.parse_args()
    if args.yes and not args.owner:
        parser.error("非交互上传必须显式指定 --owner。")
    args.data = vault.plain_path(args.data.expanduser().absolute())
    args.key = vault.plain_path(args.key.expanduser().absolute())
    if args.action == "menu":
        menu(args)
    else:
        print(execute(args))


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        sys.exit("操作中断。如果上传已经开始，请先查状态。")
    except (ValueError, sqlite3.Error, OSError) as exc:
        sys.exit("未完成 · " + str(exc))
