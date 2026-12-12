"""Smooth stepped camera pans in a 1080p replay. Requires OpenCV, NumPy and ffmpeg.
Usage: python scripts/smooth_replay.py input.mp4 output.mp4
Keeps the original untouched. Feather corrections to zero around the spectator panels and frame edges.
"""
import subprocess
import sys

import cv2
import numpy as np


def frames(src):
    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        raise ValueError(f"Cannot open replay video: {src}")
    try:
        stride = max(1, round(cap.get(cv2.CAP_PROP_FPS)/30))
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            yield frame
            for _ in range(stride-1):
                cap.grab()
    finally:
        cap.release()


def offsets(src):
    previous = None
    window = cv2.createHanningWindow((480, 240), cv2.CV_32F)
    trajectory = [np.zeros(2)]
    for frame in frames(src):
        if frame.shape[:2] != (1080, 1920):
            raise ValueError("Expected 1080p footage")
        patch = cv2.cvtColor(frame[300:780:2, 480:1440:2], cv2.COLOR_BGR2GRAY).astype(np.float32)
        if previous is not None:
            shift, score = cv2.phaseCorrelate(previous, patch.copy(), window)
            delta = np.array(shift)*2
            if score < .25 or np.linalg.norm(delta) > 32 or np.linalg.norm(delta) < 1.5:
                delta[:] = 0
            trajectory.append(trajectory[-1] + delta)
        previous = patch
    actual = np.asarray(trajectory)
    smooth = cv2.GaussianBlur(actual, (1, 19), 3, borderType=cv2.BORDER_REPLICATE)
    return np.clip(smooth - actual, -18, 18)


def render(src, dst):
    cv2.setNumThreads(2)
    adjustments = offsets(src)
    fps = cv2.VideoCapture(src).get(cv2.CAP_PROP_FPS)
    fps /= max(1, round(fps/30))
    writer = subprocess.Popen(["ffmpeg", "-v", "error", "-n", "-f", "rawvideo", "-pix_fmt", "bgr24",
                               "-s", "1920x1080", "-r", str(fps), "-i", "-", "-vf", "scale=1600:900", "-c:v", "h264_nvenc",
                               "-cq", "23", "-b:v", "0", "-pix_fmt", "yuv420p", "-movflags", "+faststart", dst],
                              stdin=subprocess.PIPE)
    mask = np.ones((1080, 1920), np.uint8)
    mask[:230, :1030] = 0  # scoreboard and clock
    mask[:280, 1580:] = 0
    mask[390:, 1510:] = 0  # notifications and minimap
    mask[760:, :215] = 0
    mask[[0,-1], :] = mask[:, [0,-1]] = 0
    weight = np.minimum(cv2.distanceTransform(mask, cv2.DIST_L2, 3)/110, 1)
    yy, xx = np.indices(mask.shape, dtype=np.float32)
    with writer:
        for frame, (x, y) in zip(frames(src), adjustments, strict=True):
            result = cv2.remap(frame, xx - weight*x, yy - weight*y, cv2.INTER_LINEAR)
            writer.stdin.write(result.data)
    if writer.returncode:
        raise RuntimeError("Video encode failed")


if __name__ == "__main__":
    render(*sys.argv[1:])
