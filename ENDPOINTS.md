# Endpoint inventory

Synapse builds from explicit method-and-path allowlists. The chat prefixes HR tools with `hr__` and IT tools with `it__`. The compact list gives the model specific ways to gather offboarding evidence and one clearly scoped action.

## HRMS on port 8001

| HTTP route | Handler | Exposure | Reason |
| --- | --- | --- | --- |
| `GET /employees` | `list_employees` | v1 and v2 | Look up HR status, department, primary email, and aliases. Its email and status filters support checking for an active rehire. |
| `GET /employees/{employee_id}` | `get_employee` | v1 and v2 | Verify one employee record and follow its rehire link. |
| `GET /exits` | `list_exits` | v1 and v2 | Find last working days in an inclusive window around the demo date. |
| `GET /health` | `get_health` | Excluded | Local operator health check. |
| `POST /admin/reset` | `reset_demo_data` | Excluded | Replaces the synthetic HR database. This is an operator action. |
| `GET /payroll/{employee_id}` | `get_payroll` | Excluded | Compensation is sensitive and unnecessary for an offboarding audit. |

## IT Desk on port 8002

| HTTP route | Handler | Exposure | Reason |
| --- | --- | --- | --- |
| `GET /assets` | `list_assets` | v1 and v2 | Find assigned, returned, or lost devices and badges, including the email as entered in IT. |
| `GET /tickets` | `list_tickets` | v1 and v2 | Find support requests and check whether a proposed ticket duplicates an unresolved one. |
| `POST /tickets` | `create_ticket` | v1 and v2, approval required | Create one tracking ticket. This is the sole write in the MCP allowlist. |
| `GET /access-grants` | `list_access_grants` | v2 | Find account access and last-use dates. The live update adds this route to the API and the MCP allowlist. |
| `GET /health` | `get_health` | Excluded | Local operator health check. |
| `POST /admin/reset` | `reset_demo_data` | Excluded | Replaces the synthetic IT database. This is an operator action. |
| `GET /admin/audit-log` | `get_audit_log` | Excluded | Local operator view of service-side ticket mutations. |

## FastAPI routes in both services

| HTTP route | Exposure | Reason |
| --- | --- | --- |
| `GET` and `HEAD /openapi.json` | Excluded | Machine-readable API schema. The live-update command uses it to check readiness. |
| `GET` and `HEAD /docs` | Excluded | Interactive Swagger documentation for developers. |
| `GET` and `HEAD /docs/oauth2-redirect` | Excluded | Swagger OAuth redirect handler. |
| `GET` and `HEAD /redoc` | Excluded | Readable API reference for developers. |
