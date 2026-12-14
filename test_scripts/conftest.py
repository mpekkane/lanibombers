"""Hypothesis profiles for the movement fuzzer.

Choose one with HYPOTHESIS_PROFILE: "dev" (default, seconds), "ci" (every
commit, a minute or two) or "nightly" (hours, new seeds each run).
"""

import os

from hypothesis import HealthCheck, settings

settings.register_profile("dev", max_examples=60, deadline=None)
settings.register_profile("ci", max_examples=1500, deadline=None)
settings.register_profile(
    "nightly", max_examples=200_000, deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))
