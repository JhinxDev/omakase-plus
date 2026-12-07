# Shared helpers for TestFlight archive, export, and certificate cleanup scripts.
# Sourced by scripts/deploy-testflight-ios.sh and scripts/deploy-testflight-tvos.sh.

# shellcheck source=scripts/lib/apple_release_common.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/apple_release_common.sh"

tf_parse_common_args() { apple_parse_common_args "$@"; }
tf_validate_common_env() { apple_validate_common_env "$1" "TestFlight"; }
tf_prepare_empty_output_dir() { apple_prepare_empty_output_dir; }
tf_stage_asc_key() { apple_stage_asc_key "$@"; }
tf_inject_server_origin() { apple_inject_server_origin "$@"; }
tf_write_export_options() { apple_write_export_options "$@"; }
tf_snapshot_apple_dev_serials() { apple_snapshot_apple_dev_serials "$@"; }
tf_cleanup_ephemeral_dev_certs() { apple_cleanup_ephemeral_dev_certs "$@"; }
tf_prune_stale_api_dev_certs() { apple_prune_stale_api_dev_certs "$@"; }
tf_read_revoked_count() { apple_read_revoked_count "$@"; }
