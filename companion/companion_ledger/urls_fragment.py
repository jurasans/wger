# -*- coding: utf-8 -*-

# Imported and concatenated onto companion_api.py's own urlpatterns, which
# stays the ONE urlconf module (ROOT_URLCONF=wger.companion_api) - this
# file is never its own urlconf.
from django.urls import path

from . import aggregate_views, bootstrap_views, session_views, views, webhook_views

urlpatterns = [
    path('api/v2/ledger/purchase/', views.ledger_purchase, name='ledger_purchase'),
    path('api/v2/ledger/consume/', views.ledger_consume, name='ledger_consume'),
    path('api/v2/ledger/refund/', views.ledger_refund, name='ledger_refund'),
    path('api/v2/session-finish/', session_views.session_finish, name='session_finish'),
    path('api/v2/ledger/entitlements/', views.ledger_entitlements, name='ledger_entitlements'),
    path('api/v2/companion/aggregates/recovery-inputs/', aggregate_views.recovery_inputs, name='companion_recovery_inputs'),
    path('api/v2/companion/aggregates/logs/', aggregate_views.log_rows, name='companion_log_rows'),
    path('api/v2/companion/aggregates/latest-prs/', aggregate_views.latest_prs, name='companion_latest_prs'),
    path('api/v2/companion/aggregates/session-summaries/', aggregate_views.session_summaries, name='companion_session_summaries'),
    path('api/v2/companion/aggregates/routine-exercises/', aggregate_views.routine_exercises, name='companion_routine_exercises'),
    path('api/v2/companion/startup-reads/', bootstrap_views.startup_reads, name='companion_startup_reads'),
    path('api/v2/ledger/economy/', views.economy_sheet, name='ledger_economy'),
    path('api/v2/ledger/balance/', views.ledger_balance, name='ledger_balance'),
    path('api/v2/ledger/inventory/', views.ledger_inventory, name='ledger_inventory'),
    path('api/v2/ledger/earned-sessions/', views.ledger_earned_sessions, name='ledger_earned_sessions'),
    # S-24: trainer-only, gym-scoped (reuses wger's gym/trainer relationships).
    path('api/v2/ledger/gym-consumables/', views.ledger_gym_consumables, name='ledger_gym_consumables'),
    path('api/v2/ledger/gym-consume/', views.ledger_gym_consume, name='ledger_gym_consume'),
    path('api/v2/ledger/ticket-webhooks/<str:def_id>/', webhook_views.ticket_webhook, name='ledger_ticket_webhook'),
    path(
        'api/v2/ledger/ticket-webhooks/<str:def_id>/test/', webhook_views.ticket_webhook_test, name='ledger_ticket_webhook_test'
    ),
    path(
        'api/v2/ledger/webhook-deliveries/<uuid:delivery_id>/retry/',
        webhook_views.webhook_delivery_retry,
        name='ledger_webhook_delivery_retry',
    ),
]
