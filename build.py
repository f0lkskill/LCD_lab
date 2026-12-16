"""离线打包插件；仅显式指定启动器目录时部署。"""

import argparse
import json
from pathlib import Path
import shutil
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
FILES = ("scr.py", "panel.py", "transport.py", "vendor.zip", "icon.png",
         "addon_info.json", "README.md", "LICENSE")


def vendor(source):
    """从开发环境提取纯源码和许可证，不打包本机编译产物。"""
    target = ROOT / "vendor.tmp"
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for package, version in (("qrcode", "8.2"), ("websockets", "12.0")):
            license_file = source / f"{package}-{version}.dist-info" / "LICENSE"
            archive.write(license_file, f"{package}/LICENSE")
            if not (source / package / "__init__.py").is_file():
                raise FileNotFoundError(package)
            for path in sorted((source / package).rglob("*.py")):
                if "tests" not in path.parts:
                    archive.write(path, path.relative_to(source))
    target.replace(ROOT / "vendor.zip")


def build(launcher):
    """仅收录发布白名单，更新时保留用户启用状态。"""
    meta = json.loads((ROOT / "addon_info.json").read_text("utf8"))
    dest = ROOT / "dist" / f"LCD_lab-{meta['version']}.zip"
    dest.parent.mkdir(exist_ok=True)
    with ZipFile(dest, "w", ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(ROOT / name, "LCD_lab/" + name)
    print(dest)
    if launcher is None:
        return
    if not (launcher / "addons/WarpHook").is_dir():
        raise ValueError("未找到启动器的 addons/WarpHook")
    folder = launcher / "addons/LCD_lab"
    folder.mkdir(exist_ok=True)
    info = folder / "addon_info.json"
    if info.exists():
        meta["settings"].update(json.loads(info.read_text("utf-8-sig")).get("settings", {}))
    for name in FILES:
        if name != info.name:
            shutil.copyfile(ROOT / name, folder / name)
    info.write_text(json.dumps(meta, ensure_ascii=False, indent=4) + "\n", "utf8")
    print(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deploy", type=Path, help="启动器根目录")
    parser.add_argument("--vendor", type=Path, help="可选：从指定开发环境的包目录刷新内置源码")
    args = parser.parse_args()
    if args.vendor:
        vendor(args.vendor)
    build(args.deploy)
