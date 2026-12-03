"""Daybook Ko‘z agent."""

import os as _os

# Before OpenCV loads: its own logging and FFmpeg's go straight to stderr, past the masking of
# URLs in our logs, so keep them quiet. RTSP is read over TCP (no smeared frames from lost UDP
# packets). OpenCV opens one stream at a time (a process-wide lock) and FFmpeg's default probing
# took 1.5 s a channel, 36 s before the 24th camera of an NVR showed; half a second of probing is
# enough for a camera (its SDP carries the SPS/PPS): 0.4 s a channel on the fake NVR.
_os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
_os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")
_os.environ.setdefault(
    "OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|analyzeduration;500000|probesize;100000"
)

__version__ = "0.3.0"
