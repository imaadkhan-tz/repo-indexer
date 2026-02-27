"""
Secret scanning and redaction for source code.

Uses detect-secrets to identify hardcoded secrets in source files
and provides redaction utilities to sanitize code before storage.
"""

import base64
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from detect_secrets import SecretsCollection
from detect_secrets.settings import transient_settings

from ..utils.settings import settings

logger = logging.getLogger(__name__)


@dataclass
class SecretFinding:
    """A single secret detected in source code."""

    line_number: int  # 1-based line number
    secret_type: str  # Plugin name (e.g., "AWSKeyDetector")
    secret_value: str  # The actual secret string to redact


# Matches content inside double quotes, single quotes, and backticks.
# Handles escaped quotes within strings.
_STRING_LITERAL_RE = re.compile(
    r'"(?:[^"\\]|\\.)*"'  # "double quoted"
    r"|'(?:[^'\\]|\\.)*'"  # 'single quoted'
    r"|`(?:[^`\\]|\\.)*`"  # `backtick` (template literals)
)


# ---------------------------------------------------------------------------
# Decode-and-rescan constants
# ---------------------------------------------------------------------------

# Base64 / hex candidate patterns are compiled at init time
# using configurable min lengths from settings.

# Pattern-matching plugins only — no entropy, keyword, or IP detectors.
# Used for rescanning decoded values to avoid false positives and loops.
_RESCAN_PLUGIN_NAMES: List[str] = [
    "ArtifactoryDetector",
    "AWSKeyDetector",
    "AzureStorageKeyDetector",
    "BasicAuthDetector",
    "CloudantDetector",
    "DiscordBotTokenDetector",
    "GitHubTokenDetector",
    "GitLabTokenDetector",
    "IbmCloudIamDetector",
    "IbmCosHmacDetector",
    "JwtTokenDetector",
    "MailchimpDetector",
    "NpmDetector",
    "OpenAIDetector",
    "PrivateKeyDetector",
    "PypiTokenDetector",
    "SendGridDetector",
    "SlackDetector",
    "SoftlayerDetector",
    "SquareOAuthDetector",
    "StripeDetector",
    "TelegramBotTokenDetector",
    "TwilioKeyDetector",
]


def _try_decode_base64(value: str, min_length: int) -> Optional[str]:
    """
    Attempt to decode a string as base64 (standard or URL-safe).

    Returns the decoded UTF-8 string, or None if decoding fails
    or the result is not valid UTF-8.
    """
    if len(value) < min_length:
        return None

    # Normalize URL-safe base64 to standard
    normalized = value.replace("-", "+").replace("_", "/")

    # Add padding if needed
    padding_needed = len(normalized) % 4
    if padding_needed:
        normalized += "=" * (4 - padding_needed)

    try:
        decoded_bytes = base64.b64decode(normalized, validate=True)
        return decoded_bytes.decode("utf-8")
    except Exception:
        return None


def _try_decode_hex(value: str, min_length: int) -> Optional[str]:
    """
    Attempt to decode a string as hexadecimal.

    Returns the decoded UTF-8 string, or None if the value has
    odd length, invalid hex chars, or non-UTF-8 decoded bytes.
    """
    if len(value) < min_length or len(value) % 2 != 0:
        return None

    try:
        decoded_bytes = bytes.fromhex(value)
        return decoded_bytes.decode("utf-8")
    except Exception:
        return None


def _build_plugins_config() -> list:
    """Build the detect-secrets plugins list from settings."""
    plugins = [
        # Regex-based detectors (known secret formats)
        {"name": "ArtifactoryDetector"},
        {"name": "AWSKeyDetector"},
        {"name": "AzureStorageKeyDetector"},
        {"name": "BasicAuthDetector"},
        {"name": "CloudantDetector"},
        {"name": "DiscordBotTokenDetector"},
        {"name": "GitHubTokenDetector"},
        {"name": "GitLabTokenDetector"},
        {"name": "IbmCloudIamDetector"},
        {"name": "IbmCosHmacDetector"},
        {"name": "IPPublicDetector"},
        {"name": "JwtTokenDetector"},
        {"name": "MailchimpDetector"},
        {"name": "NpmDetector"},
        {"name": "OpenAIDetector"},
        {"name": "PrivateKeyDetector"},
        {"name": "PypiTokenDetector"},
        {"name": "SendGridDetector"},
        {"name": "SlackDetector"},
        {"name": "SoftlayerDetector"},
        {"name": "SquareOAuthDetector"},
        {"name": "StripeDetector"},
        {"name": "TelegramBotTokenDetector"},
        {"name": "TwilioKeyDetector"},
        # Entropy-based detectors
        {
            "name": "Base64HighEntropyString",
            "limit": settings.secret_scanning_base64_entropy_limit,
        },
        {
            "name": "HexHighEntropyString",
            "limit": settings.secret_scanning_hex_entropy_limit,
        },
    ]
    # Keyword-based detector (disabled by default — high false-positive rate on source code)
    if settings.secret_scanning_keyword_detector_enabled:
        plugins.append({"name": "KeywordDetector"})
    return plugins


def _build_value_denylist() -> Set[str]:
    """Build the lowercase set of values to never redact."""
    return {v.lower() for v in settings.secret_scanning_value_denylist}


class SecretScanner:
    """
    Scans source code for hardcoded secrets using detect-secrets.

    Uses transient_settings() for full control over plugins, entropy
    thresholds, and filters. All 27 built-in plugins are enabled.
    Configuration is read from app settings (env vars).
    """

    def __init__(self):
        self._plugins_config = _build_plugins_config()
        self._filters_to_disable = settings.secret_scanning_disabled_filters
        self._value_denylist = _build_value_denylist()
        self._min_secret_length = settings.secret_scanning_min_secret_length
        self._decode_and_rescan = settings.secret_scanning_decode_and_rescan
        self._min_base64_length = settings.secret_scanning_min_base64_length
        self._min_hex_length = settings.secret_scanning_min_hex_length
        self._base64_candidate_re = re.compile(
            r"[A-Za-z0-9+/\-_]{" + str(self._min_base64_length) + r",}={0,2}"
        )
        self._hex_candidate_re = re.compile(
            r"[0-9a-fA-F]{" + str(self._min_hex_length) + r",}"
        )
        self._rescan_plugins = (
            self._build_rescan_plugins() if self._decode_and_rescan else []
        )

    def scan_string(self, content: str, filename: str) -> List[SecretFinding]:
        """
        Scan source code string for secrets.

        Writes content to a temp file (detect-secrets operates on file paths),
        runs all plugins, and returns findings with extracted secret values.

        Args:
            content: The source code text
            filename: Original filename (extension used for heuristics)

        Returns:
            List of SecretFinding objects for each detected secret
        """
        if not content or not content.strip():
            return []

        _, ext = os.path.splitext(filename)

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=ext or ".txt",
                delete=True,
                encoding="utf-8",
            ) as tmp:
                tmp.write(content)
                tmp.flush()

                secrets = SecretsCollection()
                with transient_settings(
                    {"plugins_used": self._plugins_config}
                ) as s:
                    s.disable_filters(*self._filters_to_disable)
                    secrets.scan_file(tmp.name)

                return self._extract_findings(secrets, content)
        except Exception as e:
            logger.error("Secret scanning failed for %s: %s", filename, e)
            return []

    def _extract_findings(
        self,
        secrets: SecretsCollection,
        content: str,
    ) -> List[SecretFinding]:
        """
        Convert detect-secrets results to SecretFinding objects.

        Uses the detected secret value from detect-secrets to identify
        which specific string literal on the flagged line to redact,
        rather than redacting all strings on the line.
        """
        lines = content.splitlines()
        findings = []
        seen_lines: dict[int, set[str]] = {}

        for _filename, secret_set in secrets.data.items():
            for secret in secret_set:
                line_num = secret.line_number  # 1-based
                secret_type = secret.type
                detected_value = secret.secret_value

                if line_num < 1 or line_num > len(lines):
                    continue

                line = lines[line_num - 1]

                # Extract string literals from the flagged line
                string_values = _extract_string_literals(
                    line, self._min_secret_length
                )

                # Use detected_value to find which string literal(s) matched.
                # Keep only literals that contain the detected value
                # (handles truncated matches like JWTs).
                if detected_value:
                    matching = [
                        v for v in string_values if detected_value in v
                    ]
                    if matching:
                        string_values = matching
                    else:
                        # Detected value isn't inside any quoted string on
                        # this line (e.g., a high-entropy class name like
                        # SupabaseConnectionError triggered the detector).
                        # Skip rather than flagging all unrelated strings.
                        continue

                # Deduplicate per-line to avoid redundant findings
                if line_num not in seen_lines:
                    seen_lines[line_num] = set()

                for value in string_values:
                    # Skip common non-secret values (case-insensitive)
                    if value.lower() in self._value_denylist:
                        continue

                    if value not in seen_lines[line_num]:
                        seen_lines[line_num].add(value)
                        findings.append(
                            SecretFinding(
                                line_number=line_num,
                                secret_type=secret_type,
                                secret_value=value,
                            )
                        )

        # Pass 2: decode-and-rescan
        if self._decode_and_rescan:
            decoded_findings = self._scan_decoded_values(content, findings)
            findings.extend(decoded_findings)

        return findings

    # ------------------------------------------------------------------
    # Decode-and-rescan methods
    # ------------------------------------------------------------------

    def _build_rescan_plugins(self) -> list:
        """
        Instantiate pattern-matching detect-secrets plugins for rescanning
        decoded values. Called once during __init__ and reused across scans.
        """
        rescan_config = [{"name": n} for n in _RESCAN_PLUGIN_NAMES]
        plugins = []
        try:
            with transient_settings({"plugins_used": rescan_config}):
                from detect_secrets.settings import get_plugins

                plugins = list(get_plugins())
        except Exception as e:
            logger.error("Failed to initialize rescan plugins: %s", e)
        return plugins

    def _scan_decoded_values(
        self,
        content: str,
        existing_findings: List[SecretFinding],
    ) -> List[SecretFinding]:
        """
        Second-pass scan: decode string literals as base64/hex and
        re-scan decoded content against pattern-matching plugins.

        Iterates ALL lines (not just flagged ones) since the whole
        point is to catch secrets that evade the initial scan.

        Values already caught by a pattern-matching plugin in pass 1
        are skipped. Values caught only by entropy/keyword detectors
        are still decoded and rescanned to identify the specific
        secret type.
        """
        if not self._rescan_plugins:
            return []

        lines = content.splitlines()

        # Only skip values caught by pattern-matching plugins (not entropy/keyword).
        # Entropy-detected values should still be decoded to identify the real type.
        _pattern_plugin_names = set(_RESCAN_PLUGIN_NAMES)
        already_flagged: Set[str] = {
            f.secret_value
            for f in existing_findings
            if f.secret_type in _pattern_plugin_names
        }

        new_findings: List[SecretFinding] = []
        seen: Dict[int, Set[str]] = {}

        for line_num_0based, line in enumerate(lines):
            line_num = line_num_0based + 1

            string_values = _extract_string_literals(
                line, self._min_secret_length
            )

            for original_value in string_values:
                if original_value in already_flagged:
                    continue
                if original_value.lower() in self._value_denylist:
                    continue

                decode_results = self._try_all_decodings(original_value)

                for encoding_name, decoded_value in decode_results:
                    matched_plugin = self._check_decoded_against_plugins(
                        decoded_value
                    )
                    if matched_plugin is not None:
                        if line_num not in seen:
                            seen[line_num] = set()
                        if original_value not in seen[line_num]:
                            seen[line_num].add(original_value)
                            new_findings.append(
                                SecretFinding(
                                    line_number=line_num,
                                    secret_type=f"{encoding_name}:{matched_plugin}",
                                    secret_value=original_value,
                                )
                            )
                        break  # One match per original value is sufficient

        return new_findings

    def _try_all_decodings(
        self, value: str
    ) -> List[Tuple[str, str]]:
        """
        Attempt to decode a string value as base64 and hex.

        Uses fullmatch to only decode if the entire value is a
        valid encoded string (no partial matches).
        """
        results: List[Tuple[str, str]] = []

        if self._base64_candidate_re.fullmatch(value):
            decoded = _try_decode_base64(value, self._min_base64_length)
            if decoded and decoded != value:
                results.append(("Base64Decoded", decoded))

        if self._hex_candidate_re.fullmatch(value):
            decoded = _try_decode_hex(value, self._min_hex_length)
            if decoded and decoded != value:
                results.append(("HexDecoded", decoded))

        return results

    def _check_decoded_against_plugins(
        self, decoded_value: str
    ) -> Optional[str]:
        """
        Run a decoded string against pattern-matching plugins.

        Returns the class name of the first matching plugin, or None.
        """
        for plugin in self._rescan_plugins:
            try:
                if any(True for _ in plugin.analyze_string(decoded_value)):
                    return plugin.__class__.__name__
            except Exception:
                continue
        return None


class SecretRedactor:
    """Redacts secret values in source code text."""

    def __init__(self):
        self._placeholder = settings.secret_scanning_redacted_placeholder

    def redact(self, source: str, findings: List[SecretFinding]) -> str:
        """
        Redact secrets in source code.

        Uses two strategies depending on the secret value length:
        - Long values (>= 12 chars): global str.replace — safe because
          long high-entropy strings are extremely unlikely to collide
          with unrelated code.
        - Short values (< 12 chars): line-scoped replacement — only
          replaces on the specific line where the secret was found,
          to avoid collateral damage from common short strings.

        Args:
            source: Original source code
            findings: List of secret findings from SecretScanner

        Returns:
            Source code with secret values replaced by placeholder.
            Returns the original source unchanged if redaction fails.
        """
        if not findings or not source:
            return source

        try:
            # Partition into long (safe for global replace) and short (line-scoped)
            long_secrets: set[str] = set()
            short_secrets: dict[int, set[str]] = {}  # line_number -> values

            for finding in findings:
                if len(finding.secret_value) >= 12:
                    long_secrets.add(finding.secret_value)
                else:
                    if finding.line_number not in short_secrets:
                        short_secrets[finding.line_number] = set()
                    short_secrets[finding.line_number].add(finding.secret_value)

            result = source

            # Global replacement for long secrets
            for secret_value in long_secrets:
                result = result.replace(secret_value, self._placeholder)

            # Line-scoped replacement for short secrets
            if short_secrets:
                lines = result.splitlines(keepends=True)
                for line_num, values in short_secrets.items():
                    idx = line_num - 1  # 0-based
                    if 0 <= idx < len(lines):
                        line = lines[idx]
                        for value in values:
                            # Skip if already redacted by a long secret replacement
                            if value not in line:
                                continue
                            line = line.replace(value, self._placeholder)
                        lines[idx] = line
                result = "".join(lines)

            return result
        except Exception as e:
            logger.error("Secret redaction failed: %s", e)
            return source


def _extract_string_literals(line: str, min_length: int) -> List[str]:
    """
    Extract the contents (without delimiters) of all string literals on a line.

    Skips strings shorter than min_length characters.
    """
    values = []
    for match in _STRING_LITERAL_RE.finditer(line):
        raw = match.group()
        value = raw[1:-1]  # strip surrounding quotes/backticks
        if len(value) >= min_length:
            values.append(value)
    return values
