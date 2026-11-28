import io
import re
from datetime import datetime
from typing import Optional
from urllib.parse import urlencode, urlsplit

import segno
import streamlit as st

from sonarr_analyzer import config, tls
from sonarr_analyzer.auth import PAIRING_CODE_LIFETIME
from sonarr_analyzer.healthcheck import API_PORT
from sonarr_analyzer.ui.components import fmt_datetime, page_header
from sonarr_analyzer.ui.resources import get_user_manager
from sonarr_analyzer.ui.session import current_user

DEVICE_WIDTHS = [3, 2, 2, 1.2]
PAIRING_URI_VERSION = 1


def pairing_uri(server_address: str, code: str, fingerprint: Optional[str]) -> str:
    """What the QR holds: sonarranalyzer://pair?v=1&url=…&code=…[&fp=…] (the apps parse it)."""
    query = {"v": PAIRING_URI_VERSION, "url": server_address.rstrip("/"), "code": code}
    if fingerprint:
        query["fp"] = fingerprint
    return "sonarranalyzer://pair?" + urlencode(query)


def default_server_address(host_header: Optional[str]) -> str:
    """SONARR_ANALYZER_PUBLIC_URL, else the browser's host on the API port."""
    if config.public_url():
        return config.public_url()
    scheme = "https" if config.tls_mode() == "self-signed" else "http"
    host = urlsplit(f"//{host_header}").hostname if host_header else None
    host = f"[{host}]" if host and ":" in host else host  # IPv6 literal
    return f"{scheme}://{host or 'localhost'}:{API_PORT}"


def _certificate_fingerprint() -> Optional[str]:
    if config.tls_mode() != "self-signed":
        return None
    cert, _ = tls.paths(config.data_dir())
    return tls.fingerprint(cert) if cert.exists() else None


def _literal(text: str) -> str:
    """Escape Markdown: device names come from API clients, never render them as links."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~$])", r"\\\1", text)


def render() -> None:
    user = current_user()
    user_mgr = get_user_manager()
    full = user_mgr.get_user(user["id"]) or {}
    actions = page_header(
        "My profile",
        f"Signed in as **{user['username']}** · member since "
        f"{fmt_datetime(full.get('created_at'))[:11]} · last login "
        f"{fmt_datetime(full.get('last_login'))}",
    )
    if actions.button(
        "Add mobile device", type="primary", icon=":material/qr_code:", key="add_device"
    ):
        st.session_state.pop("pairing", None)  # every opening gets a fresh code
        _add_device_dialog(user)
    _change_password(user)
    _mobile_devices(user)


def _change_password(user) -> None:
    user_mgr = get_user_manager()
    form_col, _ = st.columns([2, 3])
    with form_col, st.form("change_password", border=True):
        st.subheader("Change password", anchor=False)
        current_pw = st.text_input("Current password", type="password", key="cp_current")
        new_pw = st.text_input(
            "New password", type="password", key="cp_new", help="At least 8 characters"
        )
        confirm_pw = st.text_input("Confirm new password", type="password", key="cp_confirm")
        submitted = st.form_submit_button("Update password", type="primary")

    if not submitted:
        return
    if not current_pw or not new_pw or not confirm_pw:
        st.error("Please fill in all fields")
    elif new_pw != confirm_pw:
        st.error("New passwords do not match")
    elif not user_mgr.verify_password(user["id"], current_pw):
        st.error("Current password is incorrect")
    else:
        ok, msg = user_mgr.update_password(user["id"], new_pw)
        (st.success if ok else st.error)("Password updated" if ok else msg)


def _mobile_devices(user) -> None:
    user_mgr = get_user_manager()
    st.subheader("Mobile devices", anchor=False)
    st.caption(
        "Phones signed in to the mobile apps. Revoking a device signs it out on its next "
        "request; changing your password signs out all of them."
    )
    fingerprint = _certificate_fingerprint()
    if fingerprint:
        st.caption(
            "HTTPS certificate fingerprint (SHA-256), to compare when an app asks: "
            f"`{tls.grouped(fingerprint)}`"
        )
    flash = st.session_state.pop("profile_flash", None)
    if flash:
        st.success(flash)

    devices = user_mgr.list_api_tokens(user["id"])
    if not devices:
        st.caption("No devices yet.")
        return
    with st.container(border=True):
        for col, label in zip(st.columns(DEVICE_WIDTHS), ["Device", "Added", "Last used", ""]):
            col.caption(f"**{label}**")
        for device in devices:
            cols = st.columns(DEVICE_WIDTHS, vertical_alignment="center")
            cols[0].markdown(f"**{_literal(device['device_name'])}**")
            cols[1].caption(fmt_datetime(device["created_at"]))
            cols[2].caption(
                fmt_datetime(device["last_used_at"]) if device["last_used_at"] else "Never"
            )
            if cols[3].button("Revoke", type="tertiary", key=f"revoke_token_{device['id']}"):
                if user_mgr.revoke_api_token(user["id"], device["id"]):
                    st.session_state["profile_flash"] = (
                        f"{_literal(device['device_name'])} signed out"
                    )
                st.rerun()


@st.dialog("Add mobile device")
def _add_device_dialog(user) -> None:
    pairing = st.session_state.get("pairing")
    if pairing is None or pairing["expires"] <= datetime.now():
        code = get_user_manager().create_pairing_code(user["id"])
        if code is None:
            st.error("Could not create a pairing code")
            return
        pairing = {"code": code, "expires": datetime.now() + PAIRING_CODE_LIFETIME}
        st.session_state["pairing"] = pairing

    st.caption("Scan this code with the Sonarr Analyzer app: Connect → Scan QR code.")
    address = st.text_input(
        "Server address",
        value=default_server_address(st.context.headers.get("host")),
        help="How the phone reaches the mobile API: the reverse proxy address, or this "
        f"server's address and port {API_PORT}",
        key="pairing_address",
    )
    if not address.startswith("https://"):
        st.warning("The apps only connect over HTTPS: use a reverse proxy or SONARR_ANALYZER_TLS.")

    qr = io.BytesIO()
    segno.make(pairing_uri(address, pairing["code"], _certificate_fingerprint()), error="m").save(
        qr, kind="png", scale=6, border=2
    )
    st.image(qr.getvalue(), width=260)
    st.caption(
        f"Expires at {pairing['expires'].strftime('%H:%M')} and works once. "
        "Close and reopen this window for a new code."
    )
