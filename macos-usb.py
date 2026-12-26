#!/usr/bin/env python3
"""Make a bootable macOS installer drive for any version from 10.10 on.

Run with --help for usage. See README.md for what has been tested.
"""
import argparse
import concurrent.futures
import filecmp
import glob
import gzip
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

CATALOG = (
    "https://swscan.apple.com/content/catalogs/others/index-27-26-15-14-13-12-10.16-"
    "10.15-10.14-10.13-10.12-10.11-10.10-10.9-mountainlion-lion-snowleopard-leopard."
    "merged-1.sucatalog.gz"
)

# Versions older than 10.13 are not full installers in the catalog. These are the
# disk images linked from https://support.apple.com/en-us/102662
OLD_RELEASES = [
    ("10.12.6", "macOS Sierra", "http://updates-http.cdn-apple.com/2019/cert/061-39476-20191023-48f365f4-0015-4c41-9f44-39d3d2aca067/InstallOS.dmg"),
    ("10.11.6", "OS X El Capitan", "http://updates-http.cdn-apple.com/2019/cert/061-41424-20191024-218af9ec-cf50-4516-9011-228c78eda3d2/InstallMacOSX.dmg"),
    ("10.10.5", "OS X Yosemite", "http://updates-http.cdn-apple.com/2019/cert/061-41343-20191023-02465f92-3ab5-4c92-bfe2-b725447a070d/InstallMacOSX.dmg"),
]

NAMES = {
    "yosemite": "10.10", "el capitan": "10.11", "sierra": "10.12", "high sierra": "10.13",
    "mojave": "10.14", "catalina": "10.15", "big sur": "11", "monterey": "12",
    "ventura": "13", "sonoma": "14", "sequoia": "15", "tahoe": "26", "golden gate": "27",
}

CACHE = os.path.expanduser(os.environ.get("MACOS_USB_CACHE", "~/Library/Caches/macos-usb"))


def die(message):
    sys.exit("Error: " + message)


def step(message):
    print("\n==> " + message, flush=True)


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def output(*args):
    return run(*args, stdout=subprocess.PIPE).stdout


def fetch(url):
    data = output("curl", "-fsSL", "--retry", "3", url)
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


def version_key(version):
    return tuple(int(part) for part in version.split("."))


# ---------------------------------------------------------------- finding versions

def read_product(item):
    """Return a release description for one catalog product, or None."""
    product_id, product = item
    urls = product.get("Distributions", {})
    url = urls.get("English") or urls.get("en")
    if not url:
        return None
    text = fetch(url).decode("utf-8", "replace")
    version = re.search(r"<key>VERSION</key>\s*<string>([\d.]+)</string>", text)
    build = re.search(r"<key>BUILD</key>\s*<string>(\w+)</string>", text)
    if not version or not build:
        return None
    names = [p["URL"].rsplit("/", 1)[1] for p in product.get("Packages", [])]
    if "InstallAssistant.pkg" in names:
        style, wanted = "modern", ["InstallAssistant.pkg"]
    elif "InstallESDDmg.pkg" in names:
        style = "split"
        wanted = ["InstallAssistantAuto.pkg", "InstallESDDmg.pkg", "RecoveryHDMetaDmg.pkg"]
        if not all(name in names for name in wanted):
            return None
    else:
        return None
    files = []
    for package in product["Packages"]:
        name = package["URL"].rsplit("/", 1)[1]
        if name in wanted:
            files.append({"name": name, "url": package["URL"].replace("http://", "https://"), "size": package["Size"]})
    return {"id": product_id, "version": version.group(1), "build": build.group(1),
            "date": product["PostDate"], "style": style, "files": files}


def releases():
    print("Reading Apple's software catalog...", file=sys.stderr, flush=True)
    catalog = plistlib.loads(fetch(CATALOG))
    installers = [
        item for item in catalog["Products"].items()
        if "InstallAssistantPackageIdentifiers" in item[1].get("ExtendedMetaInfo", {})
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        found = [release for release in pool.map(read_product, installers) if release]
    for version, name, url in OLD_RELEASES:
        found.append({"id": "dmg-" + version, "version": version, "build": "-", "date": None,
                      "style": "old", "files": [{"name": url.rsplit("/", 1)[1], "url": url,
                                                 "size": None}]})
    return sorted(found, key=lambda r: (version_key(r["version"]), str(r["date"])), reverse=True)


def pick(found, wanted):
    """Match a name ("mojave"), a version ("14", "10.13.6") or a build ("17G66")."""
    wanted = wanted.strip().lower()
    wanted = NAMES.get(wanted.replace("macos ", "").replace("os x ", ""), wanted)
    for release in found:  # newest first
        version = release["version"]
        if release["build"].lower() == wanted or version == wanted or version.startswith(wanted + "."):
            return release
    die("no installer matches '%s'. Run with --list to see what is available." % wanted)


# ---------------------------------------------------------------- downloading

def check_apple_signature(path):
    result = subprocess.run(["pkgutil", "--check-signature", path], stdout=subprocess.PIPE)
    if result.returncode or b"signed Apple Software" not in result.stdout:
        die("%s is not signed by Apple. Delete it and try again." % path)


def download(release):
    folder = os.path.join(CACHE, release["id"])
    os.makedirs(folder, exist_ok=True)
    for item in release["files"]:
        path = os.path.join(folder, item["name"])
        if not os.path.exists(path):
            print("%s: downloading from Apple" % item["name"], flush=True)
            run("curl", "-fL", "--retry", "5", "-C", "-", "-o", path + ".part", item["url"])
            os.rename(path + ".part", path)
        if item["size"] and os.path.getsize(path) != item["size"]:
            os.remove(path)
            die("%s is the wrong size and has been deleted. Run again." % item["name"])
        if path.endswith(".pkg"):
            check_apple_signature(path)
    return folder


# ---------------------------------------------------------------- building the app

def find_one(root, pattern):
    matches = sorted(glob.glob(os.path.join(glob.escape(root), "**", pattern), recursive=True))
    if not matches:
        die("could not find %s; Apple's packaging is not what this tool expects" % pattern)
    return matches[0]


class Mount:
    """Attach a disk image read-only for the duration of a with-block."""

    def __init__(self, image, where):
        self.image, self.where = image, where

    def __enter__(self):
        os.makedirs(self.where)
        run("hdiutil", "attach", "-quiet", "-nobrowse", "-readonly", self.image,
            "-mountpoint", self.where)
        return self.where

    def __exit__(self, *_):
        subprocess.run(["hdiutil", "detach", "-quiet", self.where])


def copy(source, target):
    # cp -c makes an instant APFS clone; fall back to a normal copy.
    if subprocess.run(["cp", "-c", source, target], stderr=subprocess.DEVNULL).returncode:
        shutil.copyfile(source, target)


def resign(tool, work):
    """macOS kills some old Apple signatures, so give createinstallmedia a local one."""
    signed = os.path.join(work, "createinstallmedia.signed")
    shutil.copyfile(tool, signed)
    os.chmod(signed, 0o755)
    run("codesign", "-f", "-s", "-", signed)
    os.remove(tool)
    shutil.move(signed, tool)


def build_app(release, downloads, work):
    """Assemble 'Install <name>.app' the way the scripts inside Apple's packages do.

    Apple's `installer` is not used: it rejects these install scripts on recent macOS.
    """
    major = version_key(release["version"])[0]
    expanded = os.path.join(work, "expanded")

    if release["style"] == "modern":
        run("pkgutil", "--expand-full", os.path.join(downloads, "InstallAssistant.pkg"), expanded)
        app = find_one(expanded, "Install*.app")
        support = os.path.join(app, "Contents", "SharedSupport")
        os.makedirs(support, exist_ok=True)
        shutil.move(os.path.join(expanded, "SharedSupport.dmg"),
                    os.path.join(support, "SharedSupport.dmg"))

    elif release["style"] == "split":
        run("pkgutil", "--expand-full", os.path.join(downloads, "InstallAssistantAuto.pkg"), expanded)
        app = find_one(expanded, "Install*.app")
        support = os.path.join(app, "Contents", "SharedSupport")
        os.makedirs(support, exist_ok=True)
        # InstallESDDmg.pkg is also a disk image; it is used whole, under a new name.
        copy(os.path.join(downloads, "InstallESDDmg.pkg"), os.path.join(support, "InstallESD.dmg"))
        with Mount(os.path.join(downloads, "RecoveryHDMetaDmg.pkg"), os.path.join(work, "recovery")) as recovery:
            for name in os.listdir(recovery):
                if name.endswith((".dmg", ".chunklist")):
                    copy(os.path.join(recovery, name), os.path.join(support, name))

    else:  # 10.10 to 10.12: a disk image holding one installer package
        image = os.path.join(downloads, release["files"][0]["name"])
        with Mount(image, os.path.join(work, "image")) as mounted:
            package = find_one(mounted, "*.pkg")
            check_apple_signature(package)
            run("pkgutil", "--expand-full", package, expanded)
        app = find_one(expanded, "Install*.app")
        support = os.path.join(app, "Contents", "SharedSupport")
        os.makedirs(support, exist_ok=True)
        shutil.move(find_one(expanded, "InstallESD.dmg"), os.path.join(support, "InstallESD.dmg"))
        if release["version"].startswith("10.12"):
            # Without this, Sierra's createinstallmedia rejects its own app.
            info = os.path.join(app, "Contents", "Info.plist")
            run("plutil", "-replace", "CFBundleShortVersionString", "-string", "12.6.03", info)

    if major == 10:
        resign(os.path.join(app, "Contents", "Resources", "createinstallmedia"), work)
    return app


# ---------------------------------------------------------------- the drive

def disk_info(disk):
    result = subprocess.run(["diskutil", "info", "-plist", disk], stdout=subprocess.PIPE)
    if result.returncode:
        die("%s does not exist" % disk)
    return plistlib.loads(result.stdout)


def check_disk(disk):
    """Refuse anything that is not a whole, external, physical disk."""
    if not re.fullmatch(r"disk\d+", disk):
        die("give a whole disk such as disk4, not '%s'" % disk)
    info = disk_info(disk)
    if info.get("Internal", True):
        die("%s is not an external drive" % disk)
    if not info.get("WholeDisk"):
        die("%s is not a whole disk" % disk)
    if info.get("VirtualOrPhysical") == "Virtual":
        die("%s is a disk image, not a drive" % disk)
    return info


def check_capacity(disk, release):
    size = check_disk(disk)["TotalSize"]
    if release["style"] == "old":
        needed = 8 * 10**9
    else:
        needed = sum(item["size"] for item in release["files"]) * 1.15 + 10**9
    if size < needed:
        die("%s holds %.0f GB; this version needs about %.0f GB" % (disk, size / 1e9, needed / 1e9))


def write_drive(disk, release, app):
    check_capacity(disk, release)  # again: disk numbers can change during a download
    step("Ready to erase this drive")
    run("diskutil", "list", disk)
    print("Drive: %s" % disk_info(disk).get("MediaName"))
    if input("\nEVERYTHING on %s will be deleted. Type %s to continue: " % (disk, disk)) != disk:
        die("cancelled; nothing was erased")

    step("Erasing " + disk)
    run("diskutil", "eraseDisk", "JHFS+", "MACOSUSB", "GPT", disk)
    volume = disk_info(disk + "s2").get("MountPoint")
    if not volume:
        die("could not find the new volume on " + disk)

    step("Writing the installer (enter your Mac password if asked; this takes a while)")
    command = ["sudo", os.path.join(app, "Contents", "Resources", "createinstallmedia"),
               "--volume", volume, "--nointeraction"]
    if version_key(release["version"]) < (10, 14):
        command += ["--applicationpath", app]
    run(*command)

    step("Checking the drive")
    volume = disk_info(disk + "s2")["MountPoint"]
    support = os.path.join("Contents", "SharedSupport")
    for name in os.listdir(os.path.join(app, support)):
        source = os.path.join(app, support, name)
        target = os.path.join(volume, os.path.basename(app), support, name)
        if os.path.isfile(source) and not (os.path.exists(target) and filecmp.cmp(source, target, shallow=False)):
            die("%s on the drive is missing or does not match" % name)
    run("diskutil", "eject", disk)
    step("Done. To use it, hold Option while starting the other Mac.")


# ---------------------------------------------------------------- command line

def main():
    parser = argparse.ArgumentParser(
        description="Make a bootable macOS installer drive.",
        epilog="Examples:  %(prog)s --list    %(prog)s 'high sierra' disk4    %(prog)s 14 disk4")
    parser.add_argument("version", nargs="?", help="name, version or build: mojave, 12, 10.13.6, 17G66")
    parser.add_argument("disk", nargs="?", help="the external drive to ERASE, such as disk4")
    parser.add_argument("--list", action="store_true", help="show available versions and external drives")
    parser.add_argument("--build-only", action="store_true", help="download and assemble only; touch no drive")
    args = parser.parse_args()

    if sys.platform != "darwin":
        die("this only runs on macOS")
    if args.list:
        print("%-10s %-10s %8s" % ("VERSION", "BUILD", "SIZE"))
        for release in releases():
            sizes = [item["size"] for item in release["files"]]
            size = "%.1f GB" % (sum(sizes) / 1e9) if all(sizes) else "?"
            print("%-10s %-10s %8s" % (release["version"], release["build"], size))
        run("diskutil", "list", "external", "physical")
        return
    if not args.version or not (args.disk or args.build_only):
        parser.print_help()
        return
    if os.geteuid() == 0:
        die("run without sudo; the tool asks for your password when it needs it")
    if os.uname().machine == "arm64" and subprocess.run(
            ["arch", "-x86_64", "/usr/bin/true"], stderr=subprocess.DEVNULL).returncode:
        die("Rosetta is required: softwareupdate --install-rosetta")

    disk = None
    if not args.build_only:
        disk = args.disk.replace("/dev/", "")
        check_disk(disk)  # fail before the long download

    release = pick(releases(), args.version)
    print("Selected macOS %s (%s)" % (release["version"], release["build"]))
    if disk:
        check_capacity(disk, release)

    step("Downloading (several GB the first time)")
    downloads = download(release)
    with tempfile.TemporaryDirectory(prefix="build.", dir=CACHE) as work:
        step("Assembling the installer app")
        app = build_app(release, downloads, work)
        if args.build_only:
            print("Built %s. No drive was touched." % os.path.basename(app))
            return
        write_drive(disk, release, app)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        die("'%s' failed (exit %s)" % (error.cmd[0], error.returncode))
    except KeyboardInterrupt:
        die("stopped")
