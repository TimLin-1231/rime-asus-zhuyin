"""Verify both downloaded Sparkle updates offline before publishing the feeds.

    python tools/verify_mac_update.py 1.1.2.30 RELEASE_DIR [--feeds update]

Requires cryptography. Never executes or extracts the downloaded app.
"""
import argparse
import base64
import hashlib
import plistlib
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from check_release import NS

# From the shipped 1.1.2.29 Info.plist, ZIP SHA256
# 6213ccaafe8baeacd71bdbfa255527b45c42061c81958d45191bdca0bd53b0cd.
PUBLIC = "ZgmOv7S4iHCHzJF8Do3ujWpJPhbvyY0V0P98J6oGOhw="
BASE = "https://github.com/TimLin-1231/daohui-squirrel/releases/download"
FEEDS = "https://raw.githubusercontent.com/TimLin-1231/rime-asus-zhuyin/main/update"


def verify(version: str, folder: Path, feeds: Path, name: str, ext: str) -> None:
    channel = ET.parse(feeds / name).find("channel")
    link = f"{FEEDS}/{name}"
    if channel is None or channel.findtext("link") != link or len(channel.findall("item")) != 1:
        raise ValueError(f"{name}: expected the matching channel and one item")
    enc = channel.find("item/enclosure")
    asset = f"DaoHui-{version}.{ext}"
    data = (folder / asset).read_bytes()
    expected = {"url": f"{BASE}/v{version}/{asset}", "length": str(len(data)),
                "{%s}sha256" % NS["daohui"]: hashlib.sha256(data).hexdigest(),
                "{%s}version" % NS["sparkle"]: version,
                "{%s}shortVersionString" % NS["sparkle"]: version}
    for key, value in expected.items():
        if enc is None or enc.get(key) != value:
            raise ValueError(f"{name}: mismatched {key}")
    signature = base64.b64decode(enc.get("{%s}edSignature" % NS["sparkle"], ""), validate=True)
    Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC)).verify(signature, data)
    if ext == "zip":
        from io import BytesIO
        with zipfile.ZipFile(BytesIO(data)) as archive:
            info = plistlib.loads(archive.read("DaoHui.app/Contents/Info.plist"))
        for key, value in {"SUPublicEDKey": PUBLIC, "SUFeedURL": link,
                           "CFBundleVersion": version, "CFBundleShortVersionString": version}.items():
            if info.get(key) != value:
                raise ValueError(f"{asset}: unexpected {key}")
    print(f"OK {asset} {len(data)} bytes, SHA256 {hashlib.sha256(data).hexdigest()}, Ed25519 verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--feeds", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", args.version):
        parser.error("expected a four-part version")
    try:
        for name, ext in [("appcast-macos-app.xml", "zip"), ("appcast-macos.xml", "pkg")]:
            verify(args.version, args.folder, args.feeds or args.folder, name, ext)
    except InvalidSignature:
        parser.error("invalid Sparkle signature")
    except (OSError, ValueError, KeyError, ET.ParseError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))
