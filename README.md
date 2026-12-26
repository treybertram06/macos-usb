# macos-usb

Make a bootable macOS installer drive for an older or newer Mac, including versions that
the App Store and `softwareupdate` will not download on your own Mac.

## You need

- A Mac with Python 3 and Git (`xcode-select --install` provides both).
- On Apple silicon, Rosetta: `softwareupdate --install-rosetta`
- A flash drive. **It will be erased.** 8 GB is enough for some old versions;
  use 32 GB to cover any version.
- Free disk space of about three times the installer size, and an admin password.

## Use

```bash
git clone https://github.com/treybertram06/macos-usb.git
cd macos-usb
./macos-usb.py --list                  # available versions and external drives
./macos-usb.py "high sierra" disk4     # use YOUR drive's number
```

The version can be a name (`mojave`), a number (`12`, `10.13.6`) or a build (`17G66`).
A number such as `14` picks the newest 14.x. The tool asks you to type the disk name
before erasing it, and refuses internal disks.

`--build-only` downloads and assembles the installer without touching a drive.

Downloads are kept in `~/Library/Caches/macos-usb`. Delete that folder to get the space back.

## Installing on an Intel Mac

1. Plug the drive directly into the Mac.
2. Start it while holding **Option**, and choose the installer.
3. For a clean install, first erase the internal drive in Disk Utility. This deletes
   everything on it. For High Sierra use **Mac OS Extended (Journaled)** and
   **GUID Partition Map**.

Apple silicon Macs start up differently: see
[Apple's instructions](https://support.apple.com/en-us/101578).
Check that the target Mac supports the version you choose; this tool does not check.

## What has been tested

| Versions | Status |
|---|---|
| 10.13 High Sierra | **Tested.** A full run (download, build, erase, write, check) on macOS 27, Apple silicon, matched a drive that installed on a 27-inch iMac (A1312) in every file but one: the copy of `createinstallmedia` inside the app, which differs only in its code signature. |
| 10.10 to 10.12, 10.14 and later | **Not tested.** |

The drive from the full run was compared file by file but not booted. Please report what works.

## How it works

It downloads installers from Apple's servers, assembles the installer app itself, and runs
Apple's `createinstallmedia` on your drive.

- It does not use Apple's `installer`, which rejects some older install scripts on recent
  macOS.
- For 10.x versions it re-signs `createinstallmedia` with a local (ad-hoc) signature,
  because recent macOS can kill the original.
- Downloaded packages are checked for size and Apple's signature.

This is not an Apple product and contains no Apple software. Apple can move or remove
the downloads at any time.
