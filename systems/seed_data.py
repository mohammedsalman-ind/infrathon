"""Fixed synthetic fixtures for the legacy systems and the demo scenario index."""

import random
from datetime import date, timedelta

DEPARTMENTS = ("Engineering", "Finance", "Operations", "Customer Success")


def fixtures(today: date) -> dict:
    randomizer = random.Random(42)
    employees = []
    assets = []
    tickets = []
    grants = []
    cases = {}
    asset_numbers = dict.fromkeys(("LT", "PH", "BD", "MN"), 1000)

    def relative(days: int) -> str:
        return (today + timedelta(days=days)).isoformat()

    def employee(name, department, status="active", last_day=None, rehire_of=None, aliases=()):
        record = {
            "employee_id": f"E-{1001 + len(employees)}",
            "full_name": name,
            "work_email": f"{name.lower().replace(' ', '.')}@acme.example",
            "email_aliases": list(aliases),
            "department": department,
            "manager_id": "E-1013" if name != "Avery Brooks" else None,
            "status": status,
            "hire_date": relative(-75 if rehire_of else -randomizer.randint(280, 1200)),
            "notice_date": relative(last_day - 30) if last_day is not None else None,
            "last_working_day": relative(last_day) if last_day is not None else None,
            "exit_type": "resignation" if last_day is not None else None,
            "rehire_of": rehire_of,
        }
        employees.append(record)
        return record

    models = {
        "laptop": ("LT", ("Lenovo ThinkPad T14", "Dell Latitude 5440", "MacBook Air M2")),
        "phone": ("PH", ("iPhone 14", "Pixel 8")),
        "badge": ("BD", ("HID Corporate Badge",)),
        "monitor": ("MN", ("Dell P2422H", "LG 24QP500")),
    }

    def asset(owner, asset_type="laptop", status="assigned", email=None, returned=None, assigned=-250):
        prefix, model = models[asset_type]
        asset_numbers[prefix] += 1
        record = {
            "asset_tag": f"{prefix}-{asset_numbers[prefix]}",
            "asset_type": asset_type,
            "model": randomizer.choice(model),
            "owner_email": email if email is not None else owner["work_email"],
            "owner_name": owner["full_name"],
            "status": status,
            "assigned_on": relative(assigned),
            "returned_on": relative(returned) if returned is not None else None,
        }
        assets.append(record)
        return record["asset_tag"]

    def ticket(owner, category, subject, status="open", email=None):
        record = {
            "ticket_id": f"T-{5001 + len(tickets)}",
            "requester_email": email if email is not None else owner["work_email"],
            "category": category,
            "subject": subject,
            "description": None,
            "status": status,
            "priority": randomizer.choice(("low", "medium", "high")),
            "created_on": relative(-25),
            "updated_on": relative(-4),
        }
        tickets.append(record)
        return record["ticket_id"]

    def grant(owner, system, role, last_used, status="active", email=None, granted=-200):
        record = {
            "grant_id": f"G-{7001 + len(grants)}",
            "email": email if email is not None else owner["work_email"],
            "system": system,
            "role": role,
            "granted_on": relative(granted),
            "last_used_on": relative(last_used) if last_used is not None else None,
            "status": status,
        }
        grants.append(record)
        return record["grant_id"]

    def person(record, **fields):
        return {
            "employee_id": record["employee_id"],
            "full_name": record["full_name"],
            "email": record["work_email"],
            **fields,
        }

    priya = employee("Priya Sharma", "Engineering", "exited", -3, aliases=("psharma@acme.example",))
    jordan = employee("Jordan Lee", "Operations", "exited", -6)
    elena = employee("Elena Rossi", "Finance", "exited", -9)
    samira = employee("Samira Okafor", "Operations", "exited", -13)
    diego = employee("Diego Morales", "Engineering", "exited", -18)
    theo = employee("Theo Martin", "Customer Success", "exited", -24)
    alex = employee("Alex Kim", "Engineering", "exited", -120)
    nia = employee("Nia Patel", "Finance", "notice", 4)
    omar = employee("Omar Hassan", "Engineering", "notice", 9)
    clara = employee("Clara Dubois", "Engineering", "notice", 14)
    maya_old = employee("Maya Chen", "Operations", "exited", -240)
    maya = employee("Maya Chen", "Operations", rehire_of=maya_old["employee_id"])
    avery = employee("Avery Brooks", "Operations")
    extra_names = (
        "Ada Thompson", "Marcus Reed", "Irene Park", "Luis Vega", "Dana Ahmed",
        "Sofia Silva", "Felix Bauer", "Zara Weir", "Remy Ito", "Amina Moss",
        "Oscar Davis", "Iris Hughes", "Noah Wilson", "Lina Novak", "Ravi Kumar",
        "Mira Singh", "Oscar Stone", "Nora Berg", "Eva Lo", "Leo Diaz",
        "Yara Nasser", "Luis Soto", "Noemi Blanc", "Sana Ali", "Eli Moore",
        "Jules Meyer", "Eva Santos",
    )
    for name in extra_names:
        employee(name, randomizer.choice(DEPARTMENTS))

    contractor = {"full_name": "Riley Cole", "work_email": "riley.contractor@acme.example"}
    priya_email = "PSharma@Acme.example "
    jordan_email = "  JORDAN.LEE@ACME.EXAMPLE "
    priya_laptop = asset(priya, email=priya_email)
    jordan_laptop = asset(jordan, email=jordan_email)
    elena_laptop = asset(elena)
    samira_laptop = asset(samira, status="returned", returned=-12)
    samira_phone = asset(samira, "phone")
    diego_laptop = asset(diego, status="returned", returned=-18)
    diego_badge = asset(diego, "badge", status="returned", returned=-18)
    theo_laptop = asset(theo, status="lost")
    alex_laptop = asset(alex)
    nia_assets = [asset(nia), asset(nia, "monitor")]
    omar_assets = [asset(omar), asset(omar, "badge")]
    clara_assets = [asset(clara)]
    maya_laptop = asset(maya, assigned=-67)
    contractor_laptop = asset(contractor)
    asset(avery)
    for staff, kind in zip(employees[13:18], ("laptop", "monitor", "phone", "badge", "laptop")):
        asset(staff, kind)

    priya_ticket = ticket(priya, "access", "SSO account deactivation confirmation", email=priya_email)
    jordan_ticket = ticket(jordan, "hardware", "Laptop courier collection missing", email=jordan_email)
    nia_ticket = ticket(nia, "asset-return", "Schedule workstation collection")
    avery_ticket = ticket(avery, "other", "Update knowledge base permissions")
    contractor_ticket = ticket(contractor, "access", "Renew engagement access", "resolved")
    ticket(diego, "asset-return", "Equipment return receipt", "closed")

    priya_grant = grant(priya, "github", "repo-maintainer", -1, email=priya_email)
    jordan_grant = grant(jordan, "github", "contributor", -2)
    elena_grant = grant(elena, "aws", "billing-readonly", -11)
    samira_grant = grant(samira, "vpn", "remote-user", None)
    grant(theo, "aws", "support-readonly", -26, "revoked")
    nia_grant = grant(nia, "aws", "billing-reviewer", -1)
    omar_grant = grant(omar, "github", "repo-maintainer", -2)
    clara_grant = grant(clara, "jira", "project-admin", -1)
    maya_grant = grant(maya, "github", "contributor", -1, granted=-50)
    contractor_grant = grant(contractor, "github", "outside-collaborator", -2)
    grant(avery, "slack", "workspace-member", -1)
    grant(avery, "gworkspace", "employee", -1)

    cases["A"] = {
        "assigned_laptops": [
            person(priya, asset_tag=priya_laptop), person(jordan, asset_tag=jordan_laptop),
            person(elena, asset_tag=elena_laptop),
        ],
        "returned_laptop_assigned_phone": person(
            samira, laptop_tag=samira_laptop, phone_tag=samira_phone,
        ),
        "returned_everything": person(diego, asset_tags=[diego_laptop, diego_badge]),
        "lost_laptop": person(theo, asset_tag=theo_laptop),
    }
    cases["B"] = person(alex, asset_tag=alex_laptop)
    cases["C"] = [
        person(nia, asset_tags=nia_assets), person(omar, asset_tags=omar_assets),
        person(clara, asset_tags=clara_assets),
    ]
    cases["D"] = {
        "full_name": maya["full_name"], "email": maya["work_email"],
        "old_employee_id": maya_old["employee_id"], "active_employee_id": maya["employee_id"],
        "asset_tag": maya_laptop,
    }
    cases["E"] = {
        "full_name": contractor["full_name"], "email": contractor["work_email"],
        "asset_tag": contractor_laptop, "ticket_id": contractor_ticket, "grant_id": contractor_grant,
    }
    cases["F"] = {
        "alias": person(priya, asset_tag=priya_laptop, it_email=priya_email),
        "case_whitespace": person(jordan, asset_tag=jordan_laptop, it_email=jordan_email),
    }
    cases["G"] = {
        "leavers": [person(priya, ticket_id=priya_ticket), person(jordan, ticket_id=jordan_ticket)],
        "on_notice": person(nia, ticket_id=nia_ticket), "active": person(avery, ticket_id=avery_ticket),
    }
    cases["H"] = {
        "leavers": [
            person(priya, grant_id=priya_grant), person(jordan, grant_id=jordan_grant),
            person(elena, grant_id=elena_grant), person(samira, grant_id=samira_grant),
        ],
        "on_notice": [
            person(nia, grant_id=nia_grant), person(omar, grant_id=omar_grant),
            person(clara, grant_id=clara_grant),
        ],
        "after_departure": [priya_grant, jordan_grant],
        "rehire_grant": maya_grant,
        "contractor_grant": contractor_grant,
    }
    return {"employees": employees, "assets": assets, "tickets": tickets, "grants": grants, "cases": cases}
