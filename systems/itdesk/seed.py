from systems.common import database_path, demo_today
from systems.itdesk.db import replace_all
from systems.seed_data import fixtures


def seed(data: dict | None = None) -> None:
    if data is None:
        data = fixtures(demo_today())
    replace_all(database_path("itdesk"), data["assets"], data["tickets"], data["grants"])
