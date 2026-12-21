def test_audit_log_is_staff_only(api, reporter, super_admin):
    api.force_authenticate(reporter)
    assert api.get("/api/v1/core/audit-logs/").status_code == 403
    api.force_authenticate(super_admin)
    assert api.get("/api/v1/core/audit-logs/").status_code == 200
