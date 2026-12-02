"""o2sync — download and plot recordings from Wellue/Viatom O2 oximeters (Checkme O2 Max, O2Ring, ...) over BLE.

    >>> import o2sync
    >>> result = o2sync.sync("recordings")        # scan, set clock, download new files
    >>> for rec in result.recordings:
    ...     print(rec.summary())
    >>> o2sync.save_html_report(result.recordings, "report.html")
"""
from .client import DeviceStatusError, O2Client, O2Error
from .plot import html_report, plot_matplotlib, recording_svg, save_html_report
from .recording import Recording, Sample, UnsupportedFormat
from .sync import DeviceNotFound, SyncResult, async_sync, find_device, sync
from .transport import make_transport

__version__ = "0.1.1"

__all__ = [
    "sync", "async_sync", "SyncResult", "find_device", "DeviceNotFound",
    "O2Client", "O2Error", "DeviceStatusError", "make_transport",
    "Recording", "Sample", "UnsupportedFormat",
    "html_report", "save_html_report", "recording_svg", "plot_matplotlib",
]
