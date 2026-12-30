-- Runs once, when the postgres volume is first created. Tests use fathom_test, never fathom.
CREATE DATABASE fathom_test;
-- One more per parallel worktree, so two test runs never truncate each other's tables.
CREATE DATABASE fathom_test_a;
CREATE DATABASE fathom_test_b;
