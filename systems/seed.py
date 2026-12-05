import json

from systems.common import data_dir, demo_today
from systems.hrms.seed import seed as seed_hrms
from systems.itdesk.seed import seed as seed_itdesk
from systems.seed_data import fixtures


def seed_all() -> None:
    data = fixtures(demo_today())
    seed_hrms(data)
    seed_itdesk(data)
    directory = data_dir()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "seed_cases.json").write_text(
        json.dumps(data["cases"], indent=2) + "\n", encoding="utf-8"
    )
