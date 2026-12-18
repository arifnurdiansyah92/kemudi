# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""What this app writes on cards, in the project's language.

A card's comments are read by the whole team and may end up in an addendum,
so they follow the project (``settings.lang``), not whoever moved the card.
"""

LANGS = ("id", "en")
DEFAULT = "id"

_WORDS = {
    "override": {
        "en": "**Limit passed on purpose.** {text}\n\nReason: {reason}",
        "id": "**Batas dilewati dengan sengaja.** {text}\n\nAlasan: {reason}"},
    "over": {"en": "**Over the limit.** {text}", "id": "**Melewati batas.** {text}"},
    "wip": {
        "en": "{pod} already has {count} in {group} (limit {limit}): {names}. "
              "Finish it before pulling another bet.",
        "id": "{pod} sudah punya {count} di {group} (batas {limit}): {names}. "
              "Selesaikan dulu sebelum menarik bet lain."},
    "expedite": {
        "en": "The cluster already has {count} active Expedite (limit {limit}): {names}. "
              "The Delivery Manager decides which one goes first.",
        "id": "Cluster sudah punya {count} Expedite aktif (batas {limit}): {names}. "
              "Delivery Manager memutuskan mana yang didahulukan."},
    "lane": {
        "en": "Choose a pod: a card needs a pod's lane before it is shaped or built.",
        "id": "Pilih pod: kartu perlu lane pod sebelum disusun atau dibangun."},
    "hidden": {"en": "{n} in a project you cannot open",
               "id": "{n} di proyek yang tidak bisa Anda buka"},
    "the_pod": {"en": "The pod", "id": "Pod ini"},
    "moved": {"en": "#{ref} is in {where} now; reload the board.",
              "id": "#{ref} sekarang di {where}; muat ulang papan."},
    "now_over_expedite": {
        "en": "Over the limit: the cluster has {count} active Expedite (limit {limit}).",
        "id": "Melewati batas: cluster punya {count} Expedite aktif (batas {limit})."},
    "now_over": {
        "en": "Over the limit: {pod} now has {count} bets in {group} (limit {limit}).",
        "id": "Melewati batas: {pod} sekarang punya {count} bet di {group} (batas {limit})."},
    "stays": {"en": "The card stays in {where}.", "id": "Kartu tetap di {where}."},
    "its_column": {"en": "its column", "id": "kolomnya"},
    "another_column": {"en": "another column", "id": "kolom lain"},
    "no_column": {"en": "`#{slug}` is not a column a commit can move to.",
                  "id": "`#{slug}` bukan kolom yang bisa dituju commit."},
    "pr_ready": {"en": "Pull request {link} is ready for review.",
                 "id": "Pull request {link} siap diperiksa."},
    "pr_large": {"en": " It changes {size} lines, over the {limit}-line limit: split it.",
                 "id": " Isinya {size} baris, di atas batas {limit} baris: pecah dulu."},
    "pr_merged": {"en": "Pull request {link} was merged.",
                  "id": "Pull request {link} sudah di-merge."},
    "pr_merged_by": {"en": "Pull request {link} was merged by {who}.",
                     "id": "Pull request {link} sudah di-merge oleh {who}."},
    "tasks_left": {"en": " {n} sub-task(s) are still open.",
                   "id": " {n} sub-task masih terbuka."},
    "pr_closed": {"en": "Pull request {link} was closed without a merge.",
                  "id": "Pull request {link} ditutup tanpa merge."},
}


def say(lang, key, **kwargs):
    words = _WORDS[key]
    return (words.get(lang) or words[DEFAULT]).format(**kwargs)


def lang_of(flow_project):
    """The language of a project's cards."""
    lang = ((flow_project.settings or {}) if flow_project is not None else {}).get("lang")
    return lang if lang in LANGS else DEFAULT
