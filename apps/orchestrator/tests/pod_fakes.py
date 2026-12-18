"""kemudi-back with the pod workflow on, in memory: enough of /users/me,
/projects/by_slug and /kemudi-flow to drive the pod routes end to end.

It keeps the same contract as services/kemudi-back/kemudi_flow: one PATCH per
change, 409 when a pod is full or a card has moved, history with times."""

import json
from datetime import datetime

import httpx

PEOPLE = {1: ("rani", "Rani Putri"), 2: ("sari", "Sari Ayu"), 3: ("dimas", "Dimas Bayu"),
          4: ("tono", "Tono Adi"), 5: ("maya", "Maya Sita"), 6: ("budi", "Budi Luhur"),
          7: ("outsider", "Other Person"), 8: ("admin", "Project Admin")}
DM, PDB, PDT, ANCHOR, AM, DEV, OUTSIDER, ADMIN = range(1, 9)
ORDER = ["intake", "shaping", "ready", "building", "review", "client", "live", "reviewed",
         "archived"]


def person(uid):
    return None if uid is None else {"id": uid, "username": PEOPLE[uid][0],
                                     "name": PEOPLE[uid][1]}


def auth(uid):
    return {"Authorization": f"Bearer user-{uid}"}


class FakeBack:
    """One cluster with Pod A, a client project (10) and an internal one (20)."""

    def __init__(self, clock):
        self.clock = clock  # () -> datetime
        self.cards: dict[int, dict] = {}
        self.comments: dict[int, list[str]] = {}
        self.attachments: list[dict] = []
        self.enabled = {10: True, 20: True}
        self.people = {"delivery_manager": DM, "tech_anchor": ANCHOR, "apprentice": None}
        self.pod = {"id": 1, "name": "Pod A", "pd_business": PDB, "pd_technical": PDT,
                    "limit_shaping": 1, "limit_build": 1}
        self.projects = {
            10: {"slug": "simpeg", "name": "SIMPEG", "kind": "client", "account_manager": AM,
                 "settings": {"client_name": "Dinas Contoh", "sla_days": 3, "lang": "id"}},
            20: {"slug": "intra", "name": "Intranet", "kind": "internal",
                 "account_manager": None, "settings": {"lang": "id"}}}
        self.next = 100

    # --- helpers for tests -----------------------------------------------------
    def add(self, subject="Laporan bulanan", project=10, stage="intake", lane=None, **fields):
        self.next += 1
        self.cards[self.next] = {
            "id": self.next, "ref": self.next, "project": project, "subject": subject,
            "stage": stage, "lane": lane, "blocked": False, "blocked_note": "",
            "created": self.clock().isoformat(), "due_date": None, "tags": [],
            "assigned_to": None, "owner": PDB, "version": 1, "order": self.next,
            "fields": dict(fields), "first_stage": stage, "gap": False, "log": [],
            "tasks": 0, "tasks_done": 0, "pulls": [], "status": ORDER.index(stage),
            "swimlane": lane}
        self.comments[self.next] = []
        return self.cards[self.next]

    def move(self, card, stage):
        card["log"].append({"at": self.clock().isoformat(), "by": None, "by_name": "",
                            "stage": [card["stage"], stage]})
        card["stage"] = stage

    # --- the API ------------------------------------------------------------------
    def __call__(self, request: httpx.Request) -> httpx.Response:
        token = request.headers.get("authorization", "").split(" ")[-1]
        if not token.startswith("user-"):
            return httpx.Response(401, json={})
        uid = int(token.removeprefix("user-"))
        parts = request.url.path.removeprefix("/api/v1").strip("/").split("/")
        if parts == ["users", "me"]:
            return httpx.Response(200, json={"id": uid, "username": PEOPLE[uid][0],
                                             "full_name_display": PEOPLE[uid][1]})
        if parts == ["projects", "by_slug"]:
            slug = request.url.params["slug"]
            pid = next((i for i, p in self.projects.items() if p["slug"] == slug), None)
            if pid is None or uid == OUTSIDER:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"id": pid, "i_am_admin": uid == ADMIN,
                                             "i_am_member": True})
        if parts == ["userstories", "attachments"]:
            body = request.content
            self.attachments.append({"size": len(body)})
            return httpx.Response(201, json={"id": len(self.attachments)})
        if parts[0] == "kemudi-flow":
            return self.flow(request, parts[1:], uid)
        if parts[0] == "userstories" and int(parts[1]) in self.cards:
            card = self.cards[int(parts[1])]
            return httpx.Response(200, json={"id": card["id"], "subject": card["subject"],
                                             "description": card.get("description", "")})
        return httpx.Response(404, json={"_error_message": "no such route"})

    def flow(self, request, parts, uid):
        if parts[0] == "clusters":
            if len(parts) == 1:
                return httpx.Response(200, json=[self.cluster(uid)] if uid != OUTSIDER else [])
            return httpx.Response(200, json=self.load())
        if parts[0] == "projects":
            pid = int(parts[1])
            if pid not in self.projects or uid == OUTSIDER:
                return httpx.Response(404, json={"_error_message": "not found"})
            if not self.enabled[pid]:
                return httpx.Response(200, json={"enabled": False})
            if len(parts) == 2:
                return httpx.Response(200, json=self.config(pid, uid))
            archived = request.url.params.get("archived") == "1"
            return httpx.Response(200, json={"load": self.load(), "cards": [
                c for c in self.cards.values() if c["project"] == pid
                and (archived or c["stage"] != "archived")]})
        data = json.loads(request.content) if request.content else {}
        if len(parts) == 1:
            return self.create(data, uid)
        card = self.cards.get(int(parts[1]))
        if card is None:
            return httpx.Response(404, json={"_error_message": "not found"})
        if request.method == "PATCH":
            return self.patch(card, data, uid)
        return httpx.Response(200, json=card)

    def cluster(self, uid):
        return {"id": 5, "name": "Cluster 1", "enforce": True, "expedite_limit": 1,
                **{r: person(i) for r, i in self.people.items()},
                "pods": [{**self.pod, "pd_business": person(self.pod["pd_business"]),
                          "pd_technical": person(self.pod["pd_technical"])}],
                "may_edit": uid in (DM, ADMIN),
                "projects": [{"id": i, "slug": p["slug"], "name": p["name"], "kind": p["kind"]}
                             for i, p in self.projects.items()]}

    def config(self, pid, uid):
        p = self.projects[pid]
        cluster = {k: v for k, v in self.cluster(uid).items() if k != "projects"}
        me = {"id": uid, "admin": uid == ADMIN, "member": uid != OUTSIDER,
              "delivery_manager": uid == self.people["delivery_manager"],
              "tech_anchor": uid == self.people["tech_anchor"], "apprentice": False,
              "account_manager": uid == p["account_manager"],
              "pd_business": [1] if uid == self.pod["pd_business"] else [],
              "pd_technical": [1] if uid == self.pod["pd_technical"] else [],
              "pods": [], "may_override": uid == self.people["delivery_manager"]}
        return {"enabled": True, "project": {"id": pid, "slug": p["slug"], "name": p["name"]},
                "kind": p["kind"], "account_manager": person(p["account_manager"]),
                "settings": p["settings"], "cluster": cluster, "me": me,
                "lanes": [{"swimlane": 1, "pod": None}, {"swimlane": 2, "pod": 1}]}

    def holders(self, stages, but=None):
        return [c for c in self.cards.values() if c["stage"] in stages and c["lane"] == 1
                and c is not but]

    def load(self):
        def part(stages):
            cards = self.holders(stages)
            return {"count": len(cards), "hidden": 0, "cards": [
                {"id": c["id"], "ref": c["ref"], "subject": c["subject"]} for c in cards]}

        return {"pods": [{"pod": 1, "shaping": {**part(["shaping"]), "limit": 1},
                          "build": {**part(["building", "review"]), "limit": 1},
                          "ready": part(["ready"]), "client": part(["client"]),
                          "small": {"count": 0, "cards": [], "hidden": 0}}],
                "expedite": {"count": 0, "cards": [], "hidden": 0, "limit": 1}}

    def refuse(self, card, stage, lane, data, uid):
        """The rules the tests need: one bet per group, one Expedite."""
        before = card["stage"] if card else None
        if lane == "expedite":
            active = [c for c in self.cards.values() if c["lane"] == "expedite" and c is not card
                      and c["stage"] in ORDER[1:6]]
            return ("expedite", active) if active and stage in ORDER[1:6] else None
        for group in (["shaping"], ["building", "review"]):
            if stage in group and before not in group and (
                    before is None or ORDER.index(before) < ORDER.index(stage)):
                held = self.holders(group, card)
                if held and not (data.get("kemudi_override") and uid == DM):
                    return ("wip", held)
        return None

    def create(self, data, uid):
        stage, lane = data.get("stage", "intake"), data.get("lane")
        refused = self.refuse(None, stage, lane, data, uid)
        if refused:
            return httpx.Response(409, json={"code": refused[0], "_error_message": "full"})
        card = self.add(data["subject"], data["project"], stage, lane, **data.get("fields", {}))
        card["due_date"] = data.get("due_date")
        card["description"] = data.get("description", "")
        if data.get("comment"):
            self.comments[card["id"]].append(data["comment"])
        return httpx.Response(201, json=card)

    def patch(self, card, data, uid):
        if data.get("from_stage", card["stage"]) != card["stage"]:
            return httpx.Response(409, json={"code": "moved", "_error_message": "moved",
                                             "stage": card["stage"]})
        stage, lane = data.get("stage", card["stage"]), data.get("lane", card["lane"])
        refused = self.refuse(card, stage, lane, data, uid)
        if refused:
            return httpx.Response(409, json={
                "code": refused[0], "_error_message": "Pod A already has 1", "limit": 1,
                "count": 1, "cards": [{"ref": c["ref"]} for c in refused[1]],
                "can_override": uid == DM})
        for k, v in (data.get("fields") or {}).items():
            if v in (None, ""):
                card["fields"].pop(k, None)
            else:
                card["fields"][k] = v
        card["lane"] = lane
        if stage != card["stage"]:
            self.move(card, stage)
        if "blocked" in data and data["blocked"] != card["blocked"]:
            card["blocked"] = data["blocked"]
            card["log"].append({"at": self.clock().isoformat(), "by": uid, "by_name": "",
                                "blocked": data["blocked"]})
        card["blocked_note"] = data.get("blocked_note", card["blocked_note"]) if card[
            "blocked"] else ""
        card["tags"] = [t for t in card["tags"] if t not in (data.get("tags_remove") or [])]
        if data.get("comment"):
            self.comments[card["id"]].append(data["comment"])
        return httpx.Response(200, json=card)


class Time:
    """The clock of a test: `at("11 Jan 10:00")` sets it (WIB)."""

    def __init__(self, parse):
        self.parse = parse
        self.value: datetime = parse("11 Jan 10:00")

    def at(self, text):
        self.value = self.parse(text)

    def __call__(self):
        return self.value
