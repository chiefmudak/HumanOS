-- Run with psql as schema owner after the HumanOS migration.
-- Supply schema and runtime_role with -v. Use a dedicated schema and a fresh role.
\set ON_ERROR_STOP on
BEGIN;
REVOKE CREATE ON SCHEMA :"schema" FROM PUBLIC;
GRANT USAGE ON SCHEMA :"schema" TO :"runtime_role";
SET LOCAL search_path TO :"schema", pg_catalog;

GRANT SELECT ON app_meta TO :"runtime_role";
GRANT SELECT, INSERT ON
  sessions, guests, visits, ledger, accounts, payments, reviews, auth_tokens,
  operators, notices, referral_codes, referral_settings, loyalty_rules,
  member_cards, loyalty_progress, payment_details, admin_audit, rate_windows,
  login_failures, demo_journey, demo_activity
TO :"runtime_role";

GRANT UPDATE (referral, regular, threshold) ON sessions TO :"runtime_role";
GRANT UPDATE (ref) ON guests TO :"runtime_role";
GRANT UPDATE (finish) ON visits TO :"runtime_role";
GRANT UPDATE (enabled, hash) ON accounts TO :"runtime_role";
GRANT UPDATE (status) ON payments TO :"runtime_role";
GRANT UPDATE (status, decided_at, decision) ON reviews TO :"runtime_role";
GRANT UPDATE (expires, role, guest) ON auth_tokens TO :"runtime_role";
GRANT UPDATE (enabled) ON operators TO :"runtime_role";
GRANT UPDATE (archived) ON notices TO :"runtime_role";
GRANT UPDATE (welcome) ON referral_settings TO :"runtime_role";
GRANT UPDATE (hours, hours_reward, review_reward, bonus_rate, max_percent)
  ON loyalty_rules TO :"runtime_role";
GRANT UPDATE (seconds, visits) ON loyalty_progress TO :"runtime_role";
GRANT UPDATE (hits) ON rate_windows TO :"runtime_role";
GRANT UPDATE (expires, hits) ON login_failures TO :"runtime_role";
GRANT UPDATE (step) ON demo_journey TO :"runtime_role";
GRANT UPDATE (seen) ON demo_activity TO :"runtime_role";

-- DELETE supports the existing demo-retirement transactions and rate cleanup.
GRANT DELETE ON sessions, guests, visits, ledger, accounts, payments, reviews,
  auth_tokens, notices, referral_codes, referral_settings, loyalty_rules,
  member_cards, loyalty_progress, payment_details, admin_audit, rate_windows,
  login_failures, demo_journey, demo_activity
TO :"runtime_role";
COMMIT;
