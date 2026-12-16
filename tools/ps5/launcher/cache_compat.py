"""Only explicitly verified compiler pairs can share identical 13.0.5 object files."""

# Previous and current build hashes include the source, headers and compiler.
# Source identity and object SHA-256 are mandatory even when this pair matches.
# v35 changes scheduling and the final script handoff only. v34 also preserves object output.
PREVIOUS = {
    # CONSOLE_ABI
    "216845ec6a09bc76c7fa98f103757e9d3e766e144c65720fd231b5e0dc750cca":
        "65579433d9f0a097545b788d0298e5869e06fee4bafd4343231c7f9e2f156cee",
    # FIGHTER_ABI
    "0f2bb4a02e8cf044d9e2128d0824ccb3e6c1875beead76e28b9578706f27b104":
        "c0455c3f3d29086e8e48cfde459833ddba8a453ba583c244a9137a41bbab9bdc",
}
FIRST_PARALLEL = {
    # CONSOLE_ABI
    "216845ec6a09bc76c7fa98f103757e9d3e766e144c65720fd231b5e0dc750cca":
        "e0d4bfceb1f49de04e3e2e4201e309c0c3ed88688bd99d743ffe6f98f234275b",
    # FIGHTER_ABI
    "0f2bb4a02e8cf044d9e2128d0824ccb3e6c1875beead76e28b9578706f27b104":
        "b4900a1c829f399e1ce0687df679798b49e830b13a0e8a099692b1257d80d0f2",
}


def compatible(stored, current):
    if current == stored:
        return True
    return current in PREVIOUS and stored in (PREVIOUS[current], FIRST_PARALLEL[current])
