# Arknights: Beyond Terra

[Русская версия](README.ru.md)

Beyond Terra is an unofficial Arknights fan mod for **Stellaris 4.6.1** (Steam build **26940520**). The **0.3.1 Public Beta** candidate is under development. The source checkout contains ABT's scripts, original localisation and tooling. The complete playable build requires locally installed, pinned inputs and the Near Future localisation overlay.

## What the mod includes

- Near Future provides Terra and Talos-II, the Doctor's opening event, portraits, ship sets and Seaborn content.
- ABT gives ordinary empires an Originium discovery chain, an industrial policy, processing facilities and planetary Oripathy containment.
- Selected Crusade mechanics are adapted for Stellaris 4.6.1, including Lateran law and tribunals, colony logistics, starbase industry and ship weapons.
- The complete local build supports Russian, English and Simplified Chinese.

## Build, install and test

The local Unified package uses one enabled mod. It integrates Near Future and uses selected Crusade mechanics implemented in ABT. SorboRail's translation is used for baseline comparison. Use the dedicated beta playset and start a fresh campaign. Compatibility with earlier saves and other mods that alter origins, species, technology or the same UI is unverified.

```powershell
python -m pip install --require-hashes -r requirements-ci.txt
python -m unittest discover -s tests -v
python tools/check_source.py
```

GitHub Actions runs the source checks and builds a synthetic package. The full local build and manual runs in Stellaris have their own procedures. [Build and install](docs/unified-build.md) · [Runtime qualification](docs/runtime.md) · [DLC availability](docs/dlc.md)

## Status and issues

Runtime qualification, complete translation editing and public package clearance are open. Known checks include both Doctor choices, Seaborn UI, custom ship attachments and saving and reloading. Include the Stellaris build, ABT version, enabled DLC and mods, steps, and relevant redacted log lines in an issue. [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

Beyond Terra is a fan project with no affiliation with Hypergryph or Paradox Interactive. [Credits](CREDITS.md) · [Third-party notices](THIRD_PARTY_NOTICES.md) · [Source terms](SOURCE_TERMS.md)
