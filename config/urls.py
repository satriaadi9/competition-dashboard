from allauth.account import views as allauth_account
from allauth.socialaccount import views as allauth_social
from allauth.socialaccount.providers.google import views as google
from django.urls import path
from django.views.generic import RedirectView

from accounts import views as accounts
from analytics import views as analytics
from catalog import views as catalog
from imports import views as imports
from reports import receipts
from reports import views as reports
from results import views as results

urlpatterns = [
    path("", analytics.overview, name="overview"),
    path("prodi/", analytics.prodi, name="prodi"),
    path("competitions/", analytics.competitions, name="competitions"),
    path("students/", analytics.students, name="students"),
    path("students/<path:nim>/", analytics.student, name="student"),
    path("supervisors/", analytics.supervisors, name="supervisors"),
    path("simkatmawa/", analytics.simkatmawa, name="simkatmawa"),
    path("incentive/", analytics.incentive, name="incentive"),
    path("incentive/budget/", analytics.budget_page, name="budget"),
    path("incentive/budget/export/", reports.budget_export, name="budget_export"),
    path("incentive/export/", reports.incentive_export, name="incentive_export"),
    path("incentive/receipts/", receipts.receipts, name="receipts"),
    path("incentive/receipts/accounts/", receipts.accounts_template, name="accounts_template"),
    path("incentive/receipts/upload/", receipts.accounts_upload, name="accounts_upload"),
    path("incentive/receipts/print/", receipts.receipt_print, name="receipt_print"),
    path("incentive/receipts/export/", receipts.receipt_export, name="receipt_export"),
    path("recommendations/", analytics.recommendations, name="recommendations"),
    path("forecast/", analytics.forecast_page, name="forecast"),
    path("data/", analytics.data, name="data"),
    path("data/export/", reports.data_export, name="data_export"),
    path("report/", reports.report, name="report"),
    path("report/raker/", reports.raker_export, name="raker_export"),
    path("records/new/", results.record_new, name="record_new"),
    path("records/<path:proposal_no>/edit/", results.record_edit, name="record_edit"),
    path("records/<path:proposal_no>/", results.record, name="record"),
    path("corrections/<int:pk>/remove/", results.override_remove, name="override_remove"),
    path("imports/", imports.import_list, name="import_list"),
    path("imports/columns/", imports.column_map, name="column_map"),
    path("imports/<int:pk>/", imports.import_detail, name="import_detail"),
    path("imports/<int:pk>/commit/", imports.import_commit, name="import_commit"),
    path("imports/<int:pk>/undo/", imports.import_undo, name="import_undo"),
    path("imports/<int:pk>/file/", imports.import_file, name="import_file"),
    path("names/", catalog.mappings, name="mappings"),
    path("names/<int:pk>/delete/", catalog.alias_delete, name="alias_delete"),
    path("names/columns/<int:pk>/delete/", catalog.column_delete, name="column_delete"),
    path("names/supervisor/", catalog.supervisor_toggle, name="supervisor_toggle"),
    path("settings/", catalog.settings_page, name="settings"),
    path("users/", accounts.user_list, name="user_list"),
    path("users/new/", accounts.user_edit, name="user_new"),
    path("users/<int:pk>/", accounts.user_edit, name="user_edit"),
    path("users/<int:pk>/delete/", accounts.user_delete, name="user_delete"),
    path("users/<int:pk>/view-as/", accounts.view_as, name="view_as"),
    path("view-as/stop/", accounts.stop_view_as, name="stop_view_as"),
    path("log/", accounts.audit_log, name="audit_log"),
    path("local-login/<str:token>/", accounts.local_login, name="local_login"),
    path("session/keep/", accounts.keep_session, name="keep_session"),
    # Only the parts of allauth that Google login needs.
    path("accounts/login/", allauth_account.login, name="account_login"),
    path("accounts/logout/", allauth_account.logout, name="account_logout"),
    path("accounts/google/login/", google.oauth2_login, name="google_login"),
    path("accounts/google/login/callback/", google.oauth2_callback, name="google_callback"),
    path("accounts/login/cancelled/", allauth_social.login_cancelled, name="socialaccount_login_cancelled"),
    path("accounts/login/error/", allauth_social.login_error, name="socialaccount_login_error"),
    # allauth looks these names up; there is nothing to see there.
    path("accounts/inactive/", RedirectView.as_view(pattern_name="overview"), name="account_inactive"),
    path("accounts/signup/", RedirectView.as_view(pattern_name="overview"), name="socialaccount_signup"),
    path("accounts/connections/", RedirectView.as_view(pattern_name="overview"), name="socialaccount_connections"),
]
