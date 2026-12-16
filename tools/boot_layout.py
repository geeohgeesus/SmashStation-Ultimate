from game_version import MAIN_BUILD_ID

BASES = {"main": 0x7100000000, "subsdk0": 0x7108000000, "sdk": 0x7109000000}
NRO_BASE, NRO_LIMIT, NRO_SLOT = 0x7200000000, 0x7400000000, 0x1000000
BUILD_IDS = {"main": MAIN_BUILD_ID, "subsdk0": "60C6EDBBFCEBD4176CC301D5D9CB5A6F094F936",
             "sdk": "5FD4F531C1195E9E5510C9E73F22CD39612839F8"}
SDK_START = "_ZN2nn4init5StartEmmPFvvES2_"
# The native SDK replacements call these guest functions by name during startup.
SDK_CALLBACKS = (
    "_ZN2nn2os30InitializeVirtualAddressMemoryEv",
    "_ZN2nn2oe27GetNotificationMessageEventEv",
    "_ZN2nn2os17CreateSystemEventEPNS0_15SystemEventTypeENS0_14EventClearModeEb",
    "_ZN2nn2os17SignalSystemEventEPNS0_15SystemEventTypeE",
    "_ZN2nn2os33AttachReadableHandleToSystemEventEPNS0_15SystemEventTypeEjbNS0_14EventClearModeE",
)
