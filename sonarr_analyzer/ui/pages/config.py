import streamlit as st

from sonarr_analyzer.sonarr_client import SonarrClient, SonarrError
from sonarr_analyzer.ui.resources import get_token_manager
from sonarr_analyzer.ui.session import (
    activate_instance,
    current_instance,
    current_user,
    deactivate_instance,
    use_unsaved_instance,
)


def _test_connection(sonarr_url: str, api_key: str):
    try:
        with SonarrClient(sonarr_url, api_key) as client:
            return client.test_connection()
    except SonarrError as e:
        return False, str(e)


def render() -> None:
    st.title("🔑 Sonarr Configuration")
    user = current_user()
    token_mgr = get_token_manager()

    st.markdown(f"### Sonarr Instances for **{user['username']}**")

    instances = token_mgr.list_instances(user["id"])
    if instances:
        for inst in instances:
            iname = inst["instance_name"]
            active = iname == current_instance() and st.session_state.get("current_sonarr_url")
            label = f"{'✅ ' if active else ''}**{iname}** — {inst['sonarr_url']}"
            with st.expander(label, expanded=False):
                col1, col2, col3 = st.columns(3)
                with col1:
                    if not active and st.button("🔓 Activate", key=f"act_{iname}"):
                        activate_instance(iname)
                        st.rerun()
                with col2:
                    if st.button("🗑️ Delete", key=f"del_{iname}"):
                        token_mgr.delete_token(user["id"], iname)
                        if iname == current_instance():
                            deactivate_instance()
                        st.rerun()
                with col3:
                    st.caption(f"Updated: {inst['updated_at'][:10]}")
    else:
        st.info("No instances configured yet.")

    st.markdown("---")
    st.markdown("### ➕ Add / Update Instance")

    new_name = st.text_input("Instance name", value="default", help="e.g. 'default', '4K', 'Anime'")
    sonarr_url = st.text_input("Sonarr URL", placeholder="http://192.168.1.10:8989")
    api_key = st.text_input("API Key", type="password")

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("🔌 Test Connection"):
            if not sonarr_url or not api_key:
                st.error("Please enter URL and API key")
            else:
                with st.spinner("Testing..."):
                    ok, msg = _test_connection(sonarr_url, api_key)
                if ok:
                    st.success(f"✅ {msg}")
                else:
                    st.error(f"❌ {msg}")
    with c2:
        if st.button("💾 Save Instance", type="primary"):
            if not sonarr_url or not api_key or not new_name:
                st.error("Please fill in all fields")
            else:
                ok, msg = token_mgr.save_token(user["id"], sonarr_url, api_key, new_name)
                if ok:
                    st.success(f"✅ {msg}")
                    activate_instance(new_name)
                    st.rerun()
                else:
                    st.error(f"Failed: {msg}")
    with c3:
        if st.button("✓ Use Without Saving"):
            if not sonarr_url or not api_key:
                st.error("Please enter URL and API key")
            else:
                use_unsaved_instance(new_name or "default", sonarr_url, api_key)
                st.success("✅ Configuration set for this session!")
