# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

from django.apps import AppConfig


class KemudiFlowConfig(AppConfig):
    name = "kemudi_flow"
    verbose_name = "Kemudi pod workflow"
    default_auto_field = "django.db.models.AutoField"

    def ready(self):
        # Here and not in wsgi.py: Celery and the tests move cards too.
        from . import patches

        patches.install()
