"""Daybook Ko‘z agent."""

import os as _os

# Before OpenCV loads: its own logging and FFmpeg's go straight to stderr, past the masking of
# URLs in our logs, so keep them quiet. RTSP is read over TCP (no smeared frames from lost UDP
# packets). FFmpeg's default probing took 1.5 s a channel; half a second of probing is enough for
# a camera (its SDP carries the SPS/PPS): 0.4 s a channel on the fake NVR. And OpenCV opens one
# stream at a time (a process-wide lock around FFmpeg's open) unless told FFmpeg is thread-safe,
# which it is since FFmpeg 4 (OpenCV 5.1's wheel brings avformat 63): a live wall that wants 20
# closed cameras at once (§14.7) waited 8 s for the last to open on the fake NVR, its video tiles
# behind the picture ones in no particular order; side by side all 20 open in 0.8 s.
_os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
_os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")
_os.environ.setdefault(
    "OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|analyzeduration;500000|probesize;100000"
)
_os.environ.setdefault("OPENCV_FFMPEG_IS_THREAD_SAFE", "1")

__version__ = "0.4.0"
