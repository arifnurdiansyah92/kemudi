# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""
The pod workflow on top of Taiga (a Kemudi app, not part of taiga-back).

What the board needs to accept or refuse a move lives here, next to the cards:
which status is which stage, which swimlane belongs to which pod, the limits
per pod and per cluster (they span projects), moves made by commits and pull
requests, and one bulk read of every card with its fields and status history.
Decisions, reports and everything about contracts live in apps/orchestrator.

A project is untouched until it is put on the workflow (``setup``). The only
edit outside this package is its entry in ``INSTALLED_APPS``; the hooks into
Taiga are installed from ``apps.KemudiFlowConfig.ready`` (see ``patches``).
"""
