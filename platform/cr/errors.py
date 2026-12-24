from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FieldError:
    path: str
    code: str
    line: int | None = None
    params: dict[str, Any] = field(default_factory=dict)

    def shown(self) -> dict[str, Any]:
        found: dict[str, Any] = {"path": self.path, "code": self.code}
        if self.line is not None:
            found["line"] = self.line
        if self.params:
            found["params"] = dict(self.params)
        return found


class DomainError(Exception):
    code = "error"
    status = 500
    codes: frozenset[str] = frozenset()

    def __init__(self, message: str = "", *, code: str = "", path: str = "", line: int | None = None,
                 params: dict[str, Any] | None = None, errors: tuple[FieldError, ...] = ()):
        chosen = code or type(self).code
        super().__init__(message or chosen)
        self.code = chosen
        self.errors = tuple(errors) or (FieldError(path=path, code=chosen, line=line, params=dict(params or {})),)

    @property
    def params(self) -> dict[str, Any]:
        return dict(self.errors[0].params)

    def shown(self) -> dict[str, Any]:
        return {"errors": [error.shown() for error in self.errors]}


class Invalid(DomainError):
    code = "invalid"
    status = 400
    codes = frozenset({
        "invalid", "malformed", "required", "null", "blank", "max_length", "min_length", "max_value", "min_value",
        "invalid_choice", "not_a_list", "empty", "does_not_exist", "unknown_account", "username_taken", "password_too_short",
        "turnstile_failed", "turnstile_required",
        "password_too_common", "password_entirely_numeric", "password_too_similar",
        "not_an_object", "ids_rule_form", "not_a_choice", "not_a_text", "not_a_boolean", "not_a_text_list", "not_a_positive_integer",
        "not_a_share", "not_a_path", "not_a_docker_image", "not_a_pattern", "unknown_field", "unknown_wargame", "wargame_not_checked",
        "matchup_not_allowed", "missions_need_attack_seat",
        "unknown_step", "step_not_allowed",
        "problem_not_allowed", "text_heading", "text_bare_geot", "text_hadoe", "text_middle_dot", "text_number_word", "text_screen_word", "text_too_long", "not_a_check", "not_a_key", "duplicate_key", "loot_format", "loot_not_accounts", "same_account", "creator_unseated", "wrong_password",
        "ready_ranges_over_slots", "crs_setup_replaced",
    })


class NotSignedIn(DomainError):
    code = "not_signed_in"
    status = 401
    codes = frozenset({"not_signed_in", "wrong_credentials"})


class NotAPlayer(DomainError):
    code = "not_a_player"
    status = 403
    codes = frozenset({"not_a_player", "not_staff", "csrf_failed", "account_pending", "account_disabled", "not_operator", "sign_up_internal_only",
                       "password_change_required"})


class NotFound(DomainError):
    code = "not_found"
    status = 404
    codes = frozenset({"not_found", "unknown_case", "unknown_tool", "unknown_run", "unknown_origin", "unknown_user",
                       "unknown_block", "unknown_round", "unknown_allocation", "unknown_problem",
                       "unknown_bot_run", "unknown_record"})


class NotAllowed(DomainError):
    code = "method_not_allowed"
    status = 405
    codes = frozenset({"method_not_allowed"})


class NotAcceptable(DomainError):
    code = "not_acceptable"
    status = 406
    codes = frozenset({"not_acceptable"})


class Conflict(DomainError):
    code = "conflict"
    status = 409
    codes = frozenset({
        "conflict", "round_not_started", "round_closed", "round_running", "origins_spent", "origin_blocked", "stale_version",
        "stale_revision", "already_playing", "player_taken", "in_use",
        "own_account", "loot_not_taken", "allocation_closed", "players_open", "objective_fallen", "round_started",
        "check_running", "round_open",
        "vpn_ports_full", "range_held", "account_in_play", "staff_account", "playing_elsewhere", "try_running",
        "range_outdated", "bot_runs_full",
    })


class UnsupportedMedia(DomainError):
    code = "unsupported_media_type"
    status = 415
    codes = frozenset({"unsupported_media_type"})


class EngineRefused(DomainError):
    code = "engine_refused"
    status = 422
    codes = frozenset({"engine_refused", "suricata_syntax", "crs_refused", "apply_refused"})


class TooMany(DomainError):
    code = "too_many"
    status = 429
    codes = frozenset({"too_many", "sign_in_blocked", "sign_ups_throttled"})


class ServerError(DomainError):
    code = "server_error"
    status = 500
    codes = frozenset({"server_error"})


class Unavailable(DomainError):
    code = "unavailable"
    status = 503
    codes = frozenset({
        "unavailable", "range_unavailable", "range_quota_full", "range_not_free_yet", "range_drifted",
        "attacker_unavailable", "sensor_unavailable",
        "waf_unavailable", "elastic_unavailable", "kibana_unavailable", "ground_truth_unavailable",
        "tool_unavailable", "sign_ups_closed", "turnstile_unavailable",
    })


KINDS = (Invalid, NotSignedIn, NotAPlayer, NotFound, NotAllowed, NotAcceptable, Conflict, UnsupportedMedia,
         EngineRefused, TooMany, ServerError, Unavailable)
CODES = frozenset(code for kind in KINDS for code in kind.codes)
