import React from 'react';
import { useUserContext } from '../UserContext';
import './WebSocketStatusIndicator.css';
import { useT } from '../i18n';

const WebSocketStatusIndicator: React.FC = () => {
    const { webSocketStatus } = useUserContext();
    const { t } = useT();

    const getStatusInfo = () => {
        switch (webSocketStatus) {
            case 'connected':
                return {
                    className: 'connected',
                    title: t('Real-time connection active'),
                    text: t('Connected')
                };
            case 'connecting':
                return {
                    className: 'connecting',
                    title: t('Connecting to real-time service...'),
                    text: t('Connecting')
                };
            case 'reconnecting':
                return {
                    className: 'reconnecting',
                    title: t('Connection lost. Attempting to reconnect...'),
                    text: t('Reconnecting')
                };
            case 'disconnected':
                return {
                    className: 'disconnected',
                    title: t('Real-time connection lost. Please refresh the page.'),
                    text: t('Disconnected')
                };
            default:
                return {
                    className: 'disconnected',
                    title: t('Unknown connection status'),
                    text: t('Unknown')

                };
        }
    };

    const { className, title, text } = getStatusInfo();

    return (
        <div className="websocket-status-container" title={title}>
            <div className={`status-indicator ${className}`}></div>
            <span className="status-text">{text}</span>
        </div>
    );
};

export default WebSocketStatusIndicator;
