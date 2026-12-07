# Contributing

- Keep changes within stabilisation, compatibility and localisation for 0.3.1.
- Put original game changes in `mod/`. Prefix new IDs with `abt_` and record integrations and changes to existing IDs in their manifests.
- Run the unit tests and `python tools/check_source.py` from the public checkout. Run full audits locally when a patch changes an installed input.
- For a runtime issue, include the build, playset, DLC, reproduction steps and redacted excerpts from `error.log` and `game.log`. Use a new isolated campaign if the bug is save-specific.
- Keep workshop input files, full generated reports, saves, logs, local paths and translated Near Future derivatives out of pull requests. Check the [source terms](SOURCE_TERMS.md) before submitting material.
