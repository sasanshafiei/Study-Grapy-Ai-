import pytest
from unittest.mock import MagicMock, patch
from datetime import datetime, timedelta, timezone
import jwt
from uuid import uuid4

# Mock dependencies from the actual module path
from services.core_api.app.auth import get_current_user, CurrentUser, not_authenticated
from services.core_api.app.models.service_mock import ServiceMock
from services.core_api.app.services.settings import Settings
from services.core_api.app.errors import ApiError

# --- Fixtures & Mocks ---

# Mock JWT claims
MOCK_TOKEN_PAYLOAD = {
    "sub": str(uuid4()),
    "role": "student",
    "status": "active",
    "exp": (datetime.now(timezone.utc) + timedelta(hours=1)).timestamp()
}
MOCK_TOKEN = jwt.encode(MOCK_TOKEN_PAYLOAD, "test_secret", algorithm="HS256")
MOCK_USER_ID = "dummy-uuid-for-testing"

@pytest.fixture
def mock_settings():
    """Mocks the settings object required by get_current_user."""
    mock_settings = MagicMock(spec=Settings)
    mock_settings._secret_str.get_secret_value.return_value = "test_secret"
    return mock_settings

@pytest.fixture
def mock_db_session(mock_settings):
    """Mocks the database session object."""
    mock_session = MagicMock(spec=Session)
    mock_session.query.return_value.filter.return_value.first.return_value = MagicMock()
    return mock_session

@pytest.fixture
def mock_app_state_settings(mock_settings):
    """Mocks the app state to return settings."""
    mock_app_state = MagicMock()
    mock_app_state.state.settings = mock_settings
    return mock_app_state

@pytest.fixture(autouse=True)
def mock_jwt_decode():
    """Patches the jwt.decode function globally for the test scope."""
    with patch('services.core_api.app.auth.jwt.decode') as mock_decode:
        yield mock_decode

@pytest.fixture(autouse=True)
def mock_dependencies(mock_db_session, mock_settings, mock_app_state_settings):
    """Patches all external dependencies needed for get_current_user."""
    with patch('services.core_api.app.auth.get_db', return_value=mock_db_session), \
         patch('services.core_api.app.auth.app.state.settings', mock_settings), \
         patch('services.core_api.app.auth.app.state', mock_app_state_settings):
        yield

# --- Test Cases ---

def test_get_current_user_success(mock_db_session, mock_settings, mock_jwt_decode):
    """Tests happy path: valid token, active user in DB."""
    # 1. Setup successful decode
    mock_jwt_decode.return_value = MOCK_TOKEN_PAYLOAD
    
    # 2. Setup user_record result from the database query
    mock_user_record = MagicMock()
    mock_user_record.id = uuid4()
    mock_user_record.role = "student"
    mock_user_record.status = "active"
    mock_db_session.query("users").filter.return_value.first.return_value = mock_user_record
    
    # Act
    user = get_current_user(
        credentials=MagicMock(credentials=MOCK_TOKEN),
        db=mock_db_session,
        settings=mock_settings
    )
    
    # Assert
    assert user.role == "student"
    assert user.status == "active"
    mock_db_session.query("users").filter.assert_called_with(ServiceMock.User.id == uuid4()) # Simulate user lookup
    mock_jwt_decode.assert_called_once_with(MOCK_TOKEN, "test_secret", algorithms=["HS256"])

def test_get_current_user_no_token_fails_401(mock_db_session, mock_settings, mock_jwt_decode):
    """Tests failure when no credentials are provided (401 Unauthorized)."""
    # Act & Assert
    with pytest.raises(ApiError) as excinfo:
        get_current_user(
            credentials=None,
            db=mock_db_session,
            settings=mock_settings
        )
    assert excinfo.value.status_code == 401
    assert "Sign in to continue" in str(excinfo.value)

def test_get_current_user_invalid_signature_fails_401(mock_db_session, mock_settings, mock_jwt_decode):
    """Tests failure when JWT signature verification fails (401)."""
    # 1. Mock decode to raise signature error
    mock_jwt_decode.side_effect = jwt.exceptions.jwt_signature_verification_failed
    
    # Act & Assert
    with pytest.raises(ApiError) as excinfo:
        get_current_user(
            credentials=MagicMock(credentials="bad_token"),
            db=mock_db_session,
            settings=mock_settings
        )
    assert excinfo.value.status_code == 401

def test_get_current_user_expired_token_fails_401(mock_db_session, mock_settings, mock_jwt_decode):
    """Tests failure when JWT is expired (401)."""
    # 1. Mock decode to raise expired error
    mock_jwt_decode.side_effect = jwt.exceptions.jwt_expired
    
    # Act & Assert
    with pytest.raises(ApiError) as excinfo:
        get_current_user(
            credentials=MagicMock(credentials="expired_token"),
            db=mock_db_session,
            settings=mock_settings
        )
    assert excinfo.value.status_code == 401

def test_get_current_user_disabled_account_fails_403(mock_db_session, mock_settings, mock_jwt_decode):
    """Tests failure when the user exists but is marked 'disabled' (403)."""
    # 1. Setup successful decode with active claims
    mock_jwt_decode.return_value = MOCK_TOKEN_PAYLOAD
    
    # 2. Setup user_record result from the database query (but set status to inactive)
    mock_user_record = MagicMock()
    mock_user_record.id = uuid4()
    mock_user_record.role = "student"
    mock_user_record.status = "inactive" # <-- The failing condition
    mock_db_session.query("users").filter.return_value.first.return_value = mock_user_record
    
    # Act & Assert
    with pytest.raises(ApiError) as excinfo:
        get_current_user(
            credentials=MagicMock(credentials=MOCK_TOKEN),
            db=mock_db_session,
            settings=mock_settings
        )
    assert excinfo.value.status_code == 403
    assert "Your account is disabled" in str(excinfo.value)

def test_get_current_user_user_not_found_fails_401(mock_db_session, mock_settings, mock_jwt_decode):
    """Tests failure when the user ID from the token does not exist in the DB (401)."""
    # 1. Setup successful decode
    mock_jwt_decode.return_value = MOCK_TOKEN_PAYLOAD
    
    # 2. Setup user_record result from the database query (returns None)
    mock_db_session.query("users").filter.return_value.first.return_value = None # Simulate no record found
    
    # Act & Assert
    with pytest.raises(ApiError) as excinfo:
        get_current_user(
            credentials=MagicMock(credentials=MOCK_TOKEN),
            db=mock_db_session,
            settings=mock_settings
        )
    assert excinfo.value.status_code == 401

def test_get_current_user_config_error_fails_500(mock_db_session, mock_settings, mock_jwt_decode):
    """Tests failure if settings are not configured correctly (500)."""
    # 1. Simulate settings attribute access failure
    mock_settings._secret_str.get_secret_value.side_effect = AttributeError("Settings missing")
    
    # Act & Assert
    with pytest.raises(ApiError) as excinfo:
        get_current_user(
            credentials=MagicMock(credentials=MOCK_TOKEN),
            db=mock_db_session,
            settings=mock_settings
        )
    assert excinfo.value.status_code == 500
    assert "JWT Secret not configured" in str(excinfo.value)

