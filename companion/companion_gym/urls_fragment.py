# -*- coding: utf-8 -*-

# Imported and concatenated onto companion_api.py's own urlpatterns, same
# as companion_ledger's urls_fragment.py.
from django.urls import path

from . import (
    checkin_status_views,
    custom_food_views,
    economy_version_views,
    gift_views,
    measurement_views,
    member_admin_views,
    personal_unit_views,
    saved_meal_views,
    session_comment_views,
    simple_mode_views,
    store_block_views,
    views,
    weight_entry_views,
    weight_privacy_views,
)
from . import member_records_views as records

urlpatterns = [
    path('api/v2/companion/custom-foods/', custom_food_views.custom_foods, name='companion_custom_foods'),
    path('api/v2/companion/custom-foods/<int:food_id>/', custom_food_views.custom_food_detail, name='companion_custom_food'),
    path('api/v2/companion/units/', personal_unit_views.personal_units, name='companion_personal_units'),
    path('api/v2/companion/units/<int:unit_id>/', personal_unit_views.personal_unit_detail, name='companion_personal_unit'),
    path('api/v2/companion/saved-meals/', saved_meal_views.saved_meals, name='companion_saved_meals'),
    path('api/v2/companion/saved-meals/<int:meal_id>/', saved_meal_views.saved_meal_detail, name='companion_saved_meal'),
    path(
        'api/v2/trainer/members/<int:user_id>/sessions/<uuid:session_id>/comments/',
        session_comment_views.member_session_comments,
        name='trainer_member_session_comments',
    ),
    path('api/v2/companion/session-comments/', session_comment_views.my_session_comments, name='companion_my_session_comments'),
    path(
        'api/v2/companion/session-comments/read/',
        session_comment_views.mark_my_session_comments_read,
        name='companion_my_session_comments_read',
    ),
    path('api/v2/trainer/members/<int:user_id>/weight/', weight_entry_views.member_weight, name='trainer_member_weight'),
    path('api/v2/trainer/members/hide-weight/', weight_privacy_views.gym_weight_hidden, name='trainer_hidden_weights'),
    path(
        'api/v2/trainer/members/<int:user_id>/hide-weight/',
        weight_privacy_views.member_weight_hidden,
        name='trainer_member_hide_weight',
    ),
    path('api/v2/companion/hide-weight/', weight_privacy_views.my_weight_hidden, name='companion_my_hide_weight'),
    path('api/v2/trainer/members/simple-mode/', simple_mode_views.gym_simple_mode, name='trainer_simple_modes'),
    path(
        'api/v2/trainer/members/<int:user_id>/simple-mode/',
        simple_mode_views.member_simple_mode,
        name='trainer_member_simple_mode',
    ),
    path('api/v2/companion/simple-mode/', simple_mode_views.my_simple_mode, name='companion_my_simple_mode'),
    path(
        'api/v2/trainer/members/<int:user_id>/store-blocks/',
        store_block_views.member_store_blocks,
        name='trainer_member_store_blocks',
    ),
    path('api/v2/companion/store-blocks/', store_block_views.my_store_blocks, name='companion_my_store_blocks'),
    path('api/v2/trainer/members/<int:user_id>/gifts/', gift_views.member_gifts, name='trainer_member_gifts'),
    path('api/v2/trainer/members/<int:user_id>/gifts/unlock/', gift_views.member_gift_unlock, name='trainer_member_gift_unlock'),
    path('api/v2/trainer/members/<int:user_id>/gifts/revoke/', gift_views.member_gift_revoke, name='trainer_member_gift_revoke'),
    path('api/v2/trainer/members/<int:user_id>/gifts/ticket/', gift_views.member_gift_ticket, name='trainer_member_gift_ticket'),
    path('api/v2/trainer/members/<int:user_id>/gifts/copies/', gift_views.member_gift_copies, name='trainer_member_gift_copies'),
    path('api/v2/trainer/roster/checkins/', checkin_status_views.roster_checkins, name='trainer_roster_checkins'),
    path(
        'api/v2/trainer/members/<int:user_id>/checkins/',
        checkin_status_views.member_checkins,
        name='trainer_member_checkins',
    ),
    path('api/v2/trainer/members/create/', member_admin_views.member_create, name='trainer_member_create'),
    path('api/v2/trainer/members/audit/', member_admin_views.member_audit, name='trainer_member_audit'),
    path('api/v2/trainer/members/<int:user_id>/', member_admin_views.member_detail, name='trainer_member_detail'),
    path(
        'api/v2/trainer/members/<int:user_id>/overview/',
        member_admin_views.member_overview,
        name='trainer_member_overview',
    ),
    path(
        'api/v2/trainer/members/<int:user_id>/active/',
        member_admin_views.member_set_active,
        name='trainer_member_active',
    ),
    path(
        'api/v2/trainer/members/<int:user_id>/reset-link/',
        member_admin_views.member_reset_link,
        name='trainer_member_reset_link',
    ),
    path('api/v2/trainer/members/contracts-ending/', records.contracts_ending, name='trainer_contracts_ending'),
    path('api/v2/trainer/members/<int:user_id>/notes/', records.member_notes, name='trainer_member_notes'),
    path(
        'api/v2/trainer/members/<int:user_id>/notes/<int:note_id>/',
        records.member_note_detail,
        name='trainer_member_note_detail',
    ),
    path('api/v2/trainer/members/<int:user_id>/documents/', records.member_documents, name='trainer_member_documents'),
    path(
        'api/v2/trainer/members/<int:user_id>/documents/<int:doc_id>/',
        records.member_document_detail,
        name='trainer_member_document_detail',
    ),
    path(
        'api/v2/trainer/members/<int:user_id>/documents/<int:doc_id>/download/',
        records.member_document_download,
        name='trainer_member_document_download',
    ),
    path('api/v2/trainer/members/<int:user_id>/contracts/', records.member_contracts, name='trainer_member_contracts'),
    path(
        'api/v2/trainer/members/<int:user_id>/contracts/<int:contract_id>/',
        records.member_contract_detail,
        name='trainer_member_contract_detail',
    ),
    path('api/v2/gym/contract-types/', records.contract_types, name='gym_contract_types'),
    path('api/v2/gym/contract-types/<int:item_id>/', records.contract_type_detail, name='gym_contract_type_detail'),
    path('api/v2/gym/contract-options/', records.contract_options, name='gym_contract_options'),
    path(
        'api/v2/gym/contract-options/<int:item_id>/', records.contract_option_detail, name='gym_contract_option_detail'
    ),
    path('api/v2/member/documents/', records.own_documents, name='member_own_documents'),
    path(
        'api/v2/member/documents/<int:doc_id>/download/',
        records.own_document_download,
        name='member_own_document_download',
    ),
    path('api/v2/auth/invite/accept/', member_admin_views.invite_accept, name='member_invite_accept'),
    path('api/v2/gym/economy/', views.gym_economy, name='gym_economy'),
    path('api/v2/gym/economy-versions/', economy_version_views.economy_versions, name='gym_economy_versions'),
    path(
        'api/v2/gym/economy-versions/<uuid:version_id>/',
        economy_version_views.economy_version_detail,
        name='gym_economy_version_detail',
    ),
    path(
        'api/v2/gym/economy-versions/<uuid:version_id>/publish/',
        economy_version_views.economy_version_publish,
        name='gym_economy_version_publish',
    ),
    path('api/v2/gym/economy/recompute/', economy_version_views.economy_recompute, name='gym_economy_recompute'),
    path('api/v2/gym/role/', views.gym_role, name='gym_role'),
    path('api/v2/gym/ticket-definitions/', views.gym_ticket_definitions, name='gym_ticket_definitions'),
    path(
        'api/v2/gym/ticket-definitions/<uuid:definition_id>/',
        views.gym_ticket_definition_detail,
        name='gym_ticket_definition_detail',
    ),
    path('api/v2/gym/checkin-items/', views.gym_checkin_items, name='gym_checkin_items'),
    path('api/v2/gym/checkin-items/<uuid:item_id>/', views.gym_checkin_item_detail, name='gym_checkin_item_detail'),
    path(
        'api/v2/gym/checkin-items/<uuid:item_id>/restore/',
        views.gym_checkin_item_restore,
        name='gym_checkin_item_restore',
    ),
    path(
        'api/v2/gym/checkin-items/<uuid:item_id>/opt-out/',
        views.gym_checkin_item_opt_out,
        name='gym_checkin_item_opt_out',
    ),
    path('api/v2/measurement-tools/ensure-categories/', measurement_views.ensure_categories, name='measurement_ensure_categories'),
    path('api/v2/measurement-tools/upsert/', measurement_views.upsert_measurement, name='measurement_upsert'),
    path('api/v2/measurement-tools/history/', measurement_views.history, name='measurement_history'),
]
