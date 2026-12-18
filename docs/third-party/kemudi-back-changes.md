# Changes to taiga-back in services/kemudi-back

Base: taiga-back 6.10.2 (MPL-2.0). Every file below is a modified MPL-2.0
file and stays under MPL-2.0.

| File | Change |
|---|---|
| `taiga/projects/userstories/api.py` | `get_queryset()` ignores a non-numeric `?epic=` (e.g. `null`) instead of raising a 500 on `/userstories` and `/userstories/by_ref`. |
| `taiga/importers/jira/{agile,api,common,normal,tasks}.py` | Jira Cloud compatibility: `accountId` instead of the legacy `key`/`name` user fields, and `nextPageToken` pagination. |
| `sprint_access/__init__.py` (new) | Per-role sprint access. Configuration is stored as `sprint:<id>` entries in `Role.permissions`, so there is no schema change. |
| `taiga/wsgi.py` | Imports `sprint_access` after Django setup. |
| `kemudi_flow/` (new) | The pod workflow: clusters, pods, the stage, lane and field maps, limits across projects, one-request card changes, commits and pull requests. Own tables (`kemudi_flow_*`), own routes under `/api/v1/kemudi-flow/`. |
| `settings/common.py` | One line in `INSTALLED_APPS`: `kemudi_flow`. |

`kemudi_flow` reaches into Taiga only through `kemudi_flow/patches.py`, which
wraps these functions when Django starts. A project that is not on the pod
workflow gets the stock function, unchanged:

- `UserStoryViewSet.pre_conditions_on_save` (limits on create and PATCH);
- `userstories.services.update_userstories_kanban_order_in_bulk` (limits on a
  drag, and its history row written at once instead of by Celery);
- `userstories.services.create_userstories_in_bulk`;
- `UserStoryStatusViewSet.destroy` and `SwimlaneViewSet.destroy` (a mapped
  column or lane cannot be deleted);
- `BasePushEventHook.process_event`, and the GitHub and GitLab hooks' event
  classes (pull and merge requests);
- `GitHubViewSet._validate_signature`, **on every project**: it accepts
  GitHub's SHA-256 signature and refuses a hook without a secret. Stock Taiga
  checks such a hook against an empty secret, which anybody can sign with.

`tests/integration/test_kemudi_flow.py` fails when an upstream release renames
one of them or changes its arguments.

The other rows originate from the Aegis `taiga-v2` deployment, where they
were bind-mounted over taiga-back 6.9.0. Upstream changed only
`userstories/api.py` between 6.9.0 and 6.10.2, and that change was merged with
`patch` without conflicts.

To list them from git:

```sh
git diff upstream/taiga-back/6.10.2 HEAD --stat -- services/kemudi-back
```
