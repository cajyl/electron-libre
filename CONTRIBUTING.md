# Contributing / Contribuer

Issues and pull requests are welcome, in English or in French.

- **Another car brand?** Open an issue with your model: we'll need a provider (`chargeplan/vehicle.py`, interface
  `async fetch() -> VehicleState`) and a vehicle profile (`profiles/`). Test runs on your own car will be needed.
- **A wrong price or a broken charger?** Open an issue with the source (operator's page, receipt), never a scrape of
  a third-party service whose terms forbid it.
- **Code**: `pip install -e ".[dev]" && pytest` must pass; `ruff check chargeplan tests --select E,F,W --ignore E501`
  must be clean. The interface is in French; keep sentences short and plain.
- **Never** commit personal data (addresses, plates, VINs, tokens, calendar URLs): use the example files.

Les issues et pull requests sont bienvenues, en français ou en anglais. Mêmes règles : une autre marque se construit
avec toi et ta voiture ; un prix faux se signale avec sa source ; les tests passent ; aucune donnée personnelle dans
un commit.
