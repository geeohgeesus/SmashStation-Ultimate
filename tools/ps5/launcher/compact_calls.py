"""Share the PS5 exception handler across the lifter's guarded guest calls."""
import re


# Work on the final statements so the register-cache pass has already emitted
# both its normal return path and the full register reload at the landing pad.
# The lifter emits one statement per line. An unrecognized form retains its
# original C++ handler.
_SITE = re.compile(
    r"int lp_ = 0; __try \{ (?P<body>[^\n]*?) \} "
    r"__except \(rt_eh_filter\(GetExceptionInformation\(\), sp_, (?P<pad>0x[0-9A-Fa-f]+ull)\)\) "
    r"\{ lp_ = 1; \} if \(lp_\) (?P<landing>goto L_[0-9a-f]+;|\{ [^{}\n]*?goto L_[0-9a-f]+; \})")
_CALL = re.compile(r"\b(?:(?P<fn>f_[0-9a-f]+|RT_HOOK\(rt_hook_[0-9a-f]+\))"
                   r"|rt_lookup\((?P<address>t_|0x[0-9A-Fa-f]+ull)\))\(c\);")


def compact_landing_calls(source):
    def replace(site):
        body = site["body"]
        calls = list(_CALL.finditer(body))
        if len(calls) != 1 or "__try" in body:
            return site[0]
        call = calls[0]
        helper = "rt_ps5_call_landing" if call["fn"] else "rt_ps5_lookup_landing"
        target = call["fn"] or call["address"]
        guarded = f'if ({helper}(c, {target}, sp_, {site["pad"]})) {site["landing"]}'
        return body[:call.start()] + guarded + body[call.end():]
    return _SITE.sub(replace, source)
