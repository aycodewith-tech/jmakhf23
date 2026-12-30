#!/usr/bin/env python3
"""Generate the JMAK HF app icon (.icns) using macOS Quartz — no PIL needed.

    python tools/make_icon.py <output_dir>
"""
from __future__ import annotations

import math
import shutil
import subprocess
import sys
from pathlib import Path


def draw_png(path: Path, size: int = 1024) -> bool:
    try:
        import Quartz
    except Exception as exc:
        print("Quartz not available:", exc)
        return False

    cs = Quartz.CGColorSpaceCreateDeviceRGB()
    ctx = Quartz.CGBitmapContextCreate(None, size, size, 8, size * 4, cs,
                                       Quartz.kCGImageAlphaPremultipliedLast)
    if ctx is None:
        return False
    s = float(size)

    # rounded background
    radius = s * 0.22
    rect = Quartz.CGRectMake(s * 0.04, s * 0.04, s * 0.92, s * 0.92)
    rrect = Quartz.CGPathCreateWithRoundedRect(rect, radius, radius, None)
    Quartz.CGContextAddPath(ctx, rrect)
    Quartz.CGContextClip(ctx)

    # diagonal gradient (violet -> blue)
    colors = Quartz.CFArrayCreate(None, [
        Quartz.CGColorCreateGenericRGB(0.36, 0.47, 1.0, 1.0),
        Quartz.CGColorCreateGenericRGB(0.56, 0.42, 1.0, 1.0),
        Quartz.CGColorCreateGenericRGB(0.24, 0.20, 0.55, 1.0),
    ], 3, None)
    grad = Quartz.CGGradientCreateWithColors(cs, colors, None)
    Quartz.CGContextDrawLinearGradient(ctx, grad,
                                       Quartz.CGPointMake(0, s), Quartz.CGPointMake(s, 0), 0)

    # soft highlight
    Quartz.CGContextSetRGBFillColor(ctx, 1, 1, 1, 0.10)
    Quartz.CGContextFillEllipseInRect(ctx, Quartz.CGRectMake(-s * 0.25, s * 0.55, s * 1.1, s * 0.8))

    # "M" glyph stroke
    Quartz.CGContextSetRGBStrokeColor(ctx, 1, 1, 1, 0.97)
    Quartz.CGContextSetLineWidth(ctx, s * 0.075)
    Quartz.CGContextSetLineCap(ctx, 1)
    Quartz.CGContextSetLineJoin(ctx, 1)
    Quartz.CGContextBeginPath(ctx)
    Quartz.CGContextMoveToPoint(ctx, s * 0.31, s * 0.28)
    Quartz.CGContextAddLineToPoint(ctx, s * 0.31, s * 0.72)
    Quartz.CGContextAddLineToPoint(ctx, s * 0.50, s * 0.46)
    Quartz.CGContextAddLineToPoint(ctx, s * 0.69, s * 0.72)
    Quartz.CGContextAddLineToPoint(ctx, s * 0.69, s * 0.28)
    Quartz.CGContextStrokePath(ctx)

    img = Quartz.CGBitmapContextCreateImage(ctx)
    try:
        from AppKit import NSBitmapImageRep, NSPNGFileType
    except Exception as exc:
        print("AppKit not available:", exc)
        return False
    rep = NSBitmapImageRep.alloc().initWithCGImage_(img)
    data = rep.representationUsingType_properties_(NSPNGFileType, None)
    if data is None:
        return False
    return bool(data.writeToFile_atomically_(str(path), True))


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    out.mkdir(parents=True, exist_ok=True)
    base = out / "icon_1024.png"
    if not draw_png(base):
        return 1

    iconset = out / "AppIcon.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir()
    sizes = [(16, 1), (16, 2), (32, 1), (32, 2), (128, 1), (128, 2), (256, 1), (256, 2), (512, 1), (512, 2)]
    for px, scale in sizes:
        target = iconset / (f"icon_{px}x{px}@2x.png" if scale == 2 else f"icon_{px}x{px}.png")
        subprocess.run(["sips", "-z", str(px * scale), str(px * scale), str(base), "--out", str(target)],
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    icns = out / "AppIcon.icns"
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)], check=False)
    shutil.rmtree(iconset, ignore_errors=True)
    print("icon →", icns if icns.exists() else "iconset only")
    return 0


if __name__ == "__main__":
    sys.exit(main())
