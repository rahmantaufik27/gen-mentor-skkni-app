"""
Authentication Guard Utility

Provides helper functions for protecting routes and managing authentication state.
Auth state here is frontend-only (st.session_state.logged_in / userId, etc.) set
after a successful call to the backend's /api/auth/login - it does not itself
verify anything with the server.
"""

import streamlit as st
# from utils.gating import get_content_unlock_state


def require_authentication():
    """
    Authentication Guard - Stops execution if user not authenticated.
    Call this at the start of any protected page.
    
    Main.py will automatically redirect unauthenticated users to login.
    This function just prevents the page from rendering.
    
    Usage:
        import streamlit as st
        from utils.auth_guard import require_authentication
        
        require_authentication()  # This will stop if user not logged in
        # Rest of page code here
    """
    if not st.session_state.get("logged_in"):
        st.warning("⚠️ Please login to access this page.")
        st.stop()
    return True


def is_authenticated() -> bool:
    """
    Check if user is authenticated.
    
    Returns:
        bool: True if user is logged in, False otherwise
    """
    return st.session_state.get("logged_in", False)


def get_current_user() -> dict:
    """
    Get current authenticated user information.

    Returns:
        dict: User data with keys: userId, user_name, user_email, user_photo
              (user_photo is the uploaded photo's filename, or None if the
              user hasn't uploaded one - see components/user_profile.py)
              Returns empty dict if not authenticated
    """
    if is_authenticated():
        return {
            "userId": st.session_state.get("userId"),
            "user_name": st.session_state.get("user_name"),
            "user_email": st.session_state.get("user_email"),
            "user_photo": st.session_state.get("user_photo"),
        }
    return {}


def clear_login_state():
    """Forget the signed-in learner, including the backend API token."""
    st.session_state.logged_in = False
    for key in ("userId", "user_name", "user_email", "user_photo", "auth_token"):
        st.session_state[key] = None


def logout_user():
    """
    Logout the current user.
    Clears authentication state and triggers rerun.
    Main.py will redirect to login on next render.
    """
    clear_login_state()

    st.success("✅ Logged out successfully!")
    st.rerun()

# def require_content_unlocked():
#     """
#     Content Guard - stops execution until the learner has completed at least
#     one Test/Practice stage. Call right after require_authentication().
#     """
#     state = get_content_unlock_state()
#     if not state["unlocked"]:
#         st.warning(
#             "This section unlocks once you've completed your Test / Practice."
#         )
#         if st.button("Go to Test"):
#             st.session_state.current_page = "test"
#             st.rerun()
#         st.stop()
#     return True
