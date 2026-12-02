import React from 'react';
import { useNavigate } from 'react-router-dom';
import { useUserContext } from './UserContext';
import ChangePasswordForm from './components/ChangePasswordForm';

/**
 * The owner's first sign-in: replace the starting password from .env.
 *
 * Everything else redirects here until they do (see ForcePasswordChange in
 * App.tsx), so the password somebody typed into a file never stays in use.
 * From here on the password lives only in the database.
 */
const ChangePassword: React.FC = () => {
    const navigate = useNavigate();
    const { darkMode } = useUserContext();

    return (
        <div className={`auth-page ${darkMode ? 'dark-mode' : ''}`}>
            <div className="auth-card">
                <h1 className="auth-title">Choose your password</h1>
                <p className="auth-sub">
                    You signed in with the starting password from setup. Choose your own to continue.
                </p>
                <ChangePasswordForm
                    submitLabel="Save and continue"
                    onDone={() => navigate('/select-organization', { replace: true })}
                />
            </div>
        </div>
    );
};

export default ChangePassword;
