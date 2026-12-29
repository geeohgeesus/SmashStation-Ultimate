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


# These sets use the same code generator, object layout, headers,
# link inputs and player interface. Only reporting, cache checks and file
# publication changed. Keep the exact family together for a complete player.
# Order: compiler, stock fighters, console modules, Skyline.
PUBLIC_105 = (
    "358eff49127584aa922583ef336b740e62c52fab4a2a6e8f25e353d0b6aecaea",
    "0f2bb4a02e8cf044d9e2128d0824ccb3e6c1875beead76e28b9578706f27b104",
    "4fc014286d252054097189f5e4203cefe8b0b2c15e4af72e7400c34f0316d07b",
    "b14a5fed8c5af2d5f7eb57750a9930c6dbc07f6477f4094b69f61de9c5974e8d",
)
FILTERED_TEST = (
    "52d8bc17652edd02d39f726a1ea17cff4999cb4f7dad3691c168378a5b9fac1d",
    "ff60d44a603d1d49eb8557a3df3970a8a4dc5313e2345c4f35f81b671d5e768e",
    "86b0c2392c8dfbdf102df474baf25351200bbbd1a9fb078020bbc4dd40d5535a",
    "dae45427d6113744e9ecc8c20b42ae732469f7625692f4f9fedf2a2866506934",
)
STORAGE_TEST = (
    FILTERED_TEST[0],
    "e606de645422f2e30ec15c20744824f5ec2efe8aa66f43e9e7391317ac19e404",
    "f6be93b421fb6e45468f3f32293c7223b8bd3930b8ebdf376528796c5d9a9c02",
    "0f151e259cd0212e03d44a3ad4083c608887d207fa0e03db36304406b6f10923",
)
# The loader retry is confined to the launcher. The Skyline cache also
# records the exact set of shared plugin digests. A different Smashline
# version invalidates that player even when the object ABI is compatible.
OVERLAY_TEST = (
    STORAGE_TEST[0], STORAGE_TEST[1],
    "b7777c48b28b6d3d252689fab4b05e467aca68de04b9e59b4f208c284bac9da8",
    "fb324be7ed52c4fe085c0b1fcb90d4c4f7333fca8a821fca93e8c682b76b24fc",
)
# The laptop fallback for write_atomic changed. The console still calls the
# same native writer and generates identical objects. Match whole receipts.
CACHE_106 = (
    "a086363d3030bb5db4e1d7e58890ebdd252de4cdcb55930ce471fa67c69e814d",
    "d3766ec7f952981ec6d26e280989aa2053f5dd6a58a94935e3aaa23428c11ead",
    "d1d579bed348e5c58b926432c16eb288892e89ea52294d485c7f38fecb9b7729",
    "23f460eff5b3e0aa33260cfd33569e2c8611bf9b9834af62c408cd3c6f546706",
)
_PRIOR = (PUBLIC_105, FILTERED_TEST, STORAGE_TEST, OVERLAY_TEST)
_PRIOR_OBJECTS = {new: tuple(old[i] for old in _PRIOR) for i, new in enumerate(CACHE_106)}


def plugin_player_identity(stored, current):
    if stored == current:
        return True
    if not isinstance(stored, dict) or not isinstance(current, dict) or "abi" not in current:
        return False
    # The stock receipt, plugin inputs, labels, dependencies, hooks and
    # patches must all be unchanged. The caller verifies the entire output.
    return (current["abi"] == CACHE_106[3] and compatible(stored.get("abi"), current["abi"]) and
            dict(stored, abi=current["abi"]) == current)


def compatible(stored, current):
    if current == stored:
        return True
    if current in _PRIOR_OBJECTS and stored in _PRIOR_OBJECTS[current]:
        return True
    return current in PREVIOUS and stored in (PREVIOUS[current], FIRST_PARALLEL[current])


def stock_player_identity(stored, current):
    if stored == current:
        return True
    if not isinstance(current, dict) or not isinstance(stored, dict):
        return False
    fields = ("compiler", "fighter", "console")
    if tuple(current.get(k) for k in fields) == CACHE_106[:3]:
        for prior in _PRIOR:
            if stored == dict(current, **dict(zip(fields, prior))):
                return True
        # The previous public release also reuses its verified predecessor.
        current = dict(current, **dict(zip(fields, PUBLIC_105)))
    # This pair changes only the selection of an isolated, second library.
    # Stock compiler, game, fighter and interface digests still have to match.
    if current.get("console") != PUBLIC_105[2]:
        return False
    return stored == dict(current, console="216845ec6a09bc76c7fa98f103757e9d3e766e144c65720fd231b5e0dc750cca")
