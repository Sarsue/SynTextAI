import React, { useState, useEffect, useCallback } from 'react';
import { apiFetch } from '../api';
import './KnowledgeBase.css';
import { useT } from '../i18n';
import { UploadedFile } from './types';
import { KnownWebSocketMessage, FileStatusUpdatePayload, FileStatusUpdateMessage } from '../types/websocketTypes';
import WorkspaceSelector from './WorkspaceSelector';
import { useToast } from '../contexts/ToastContext';
import {
    Library,
    FileText,
    CheckCircle2,
    XCircle,
    Upload,
    Loader2,
    FolderInput,
    Trash2,
    Archive,
    RotateCcw,
    ChevronLeft,
    ChevronRight,
} from 'lucide-react';
import { Button } from '@/components/ui/button';
import ConfirmDialog from './ConfirmDialog';
import {
    DropdownMenu,
    DropdownMenuTrigger,
    DropdownMenuContent,
    DropdownMenuLabel,
    DropdownMenuItem,
} from '@/components/ui/dropdown-menu';
import {
    Select,
    SelectTrigger,
    SelectValue,
    SelectContent,
    SelectItem,
} from '@/components/ui/select';

import { useUserContext , ALL_WORKSPACES } from '../UserContext';


interface KnowledgeBaseComponentProps {
    onFileClick: (file: UploadedFile) => void;
    darkMode?: boolean;
    onWorkspaceChange?: (workspaceId: number | null) => void;
    /** The input area and the tools, between the heading and the files. */
    children?: React.ReactNode;
}

interface FileStatus {
    [key: number]: {
        isDeleting: boolean;
        isRetrying: boolean;
        errorMessage?: string;
    };
}

const KnowledgeBaseComponent: React.FC<KnowledgeBaseComponentProps> = ({ onFileClick, darkMode = false, onWorkspaceChange, children }) => {
    const {
        files, // Renamed from userFiles
        loadUserFiles,
        deleteFileFromContext,
        filePagination,
        isLoadingFiles,
        fileError: contextFileError,
        accessChangedAt,
    } = useUserContext();
    interface FileStatusEntry { isDeleting?: boolean; isMoving?: boolean; isMarking?: boolean; isRetrying?: boolean; }

    const [fileStatus, setFileStatus] = useState<{[key: number]: FileStatusEntry}>({});
    const [pendingDelete, setPendingDelete] = useState<UploadedFile | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [currentWorkspaceId, setCurrentWorkspaceId] = useState<number | null>(null);
    const [workspaces, setWorkspaces] = useState<Array<{id: number; name: string}>>([]);
    const { addToast } = useToast();
    const { t } = useT();
    const { user, orgContext, activeOrganizationId } = useUserContext();
    // Managing documents is an organization permission. Members read and ask
    // questions; owners and admins curate what is in the knowledge base.
    const canManageDocuments = orgContext ? orgContext.can_manage_documents : true;


    useEffect(() => {
        if (contextFileError) {
            setError(contextFileError);
        } else {
            setError(null); // Clear local error if context error is gone
        }
    }, [contextFileError]);

    // Initial load, and reload whenever the selected workspace changes.
    //
    // Scoping used to be gated on `workspaces.length > 1`, using a list this
    // component fetches once on mount. Creating a second workspace left that
    // copy stale at one, so the filter silently resolved to null and switching
    // workspaces never changed the files shown. How many workspaces exist is
    // not a reason to ignore which one is selected.
    //
    // A null workspace means "everything I can see", which loadUserFiles scopes
    // to the active organization rather than leaking across tenants.
    // accessChangedAt is bumped when an owner changes what this person may
    // see, so documents in a revoked workspace disappear without a reload.
    useEffect(() => {
        loadUserFiles(filePagination.page, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
    }, [loadUserFiles, filePagination.page, filePagination.pageSize, currentWorkspaceId, accessChangedAt]);

    // Fetch workspaces for move menu
    useEffect(() => {
        if (user) {
            fetchWorkspaces();
        }
    }, [user]);

    const fetchWorkspaces = async () => {
        if (!user) return;
        try {
            const url = activeOrganizationId
                ? `/api/v1/workspaces?organization_id=${activeOrganizationId}`
                : '/api/v1/workspaces';
            const response = await apiFetch(url, {
                
            });
            if (response.ok) {
                const data = await response.json();
                console.log('Fetched workspaces for move menu:', data.items);
                setWorkspaces(data.items || []);
            }
        } catch (err) {
            console.error('Error fetching workspaces:', err);
        }
    };

    // Handle workspace change
    const handleWorkspaceChange = (workspaceId: number) => {
        console.log('Workspace changed to:', workspaceId);
        setCurrentWorkspaceId(workspaceId);
        if (onWorkspaceChange) {
            onWorkspaceChange(workspaceId);
        }
        // Files will reload automatically via useEffect
    };

    // Move file to different workspace
    const handleMoveFile = async (fileId: number, targetWorkspaceId: number) => {
        if (!user) return;
        
        setFileStatus(prev => ({
            ...prev,
            [fileId]: { ...prev[fileId], isMoving: true }
        }));
        
        try {
            const response = await apiFetch(`/api/v1/files/${fileId}/workspace`, {
                method: 'PATCH',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({ workspace_id: targetWorkspaceId }),
            });

            if (response.ok) {
                addToast(t('File moved successfully'), 'success');
                // Reload files to reflect the change
                await loadUserFiles(filePagination.page, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
            } else {
                const data = await response.json();
                addToast(data.detail || t('Failed to move file'), 'error');
            }
        } catch (error) {
            console.error('Error moving file:', error);
            addToast(t('Failed to move file'), 'error');
        } finally {
            setFileStatus(prev => ({
                ...prev,
                [fileId]: { ...prev[fileId], isMoving: false }
            }));
        }
    };


    /** Mark a document as replaced by another, or bring it back.
     *
     * Passing null clears the link, which is how somebody undoes this. The
     * server refuses cycles and cross-workspace links; this only has to make
     * the common case obvious.
     */
    const handleSupersede = async (fileId: number, replacementId: number | null) => {
        if (!user) return;

        setFileStatus(prev => ({
            ...prev,
            [fileId]: { ...prev[fileId], isMarking: true }
        }));

        try {
            const response = await apiFetch(`/api/v1/files/${fileId}/currency`, {
                method: 'PATCH',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({ superseded_by_id: replacementId }),
            });

            if (response.ok) {
                addToast(
                    replacementId === null
                        ? t('Document is current again and will be used in answers')
                        : t('Document marked as replaced. It will no longer be used in answers'),
                    'success',
                );
                await loadUserFiles(filePagination.page, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
            } else {
                const data = await response.json();
                addToast(data.detail || t('Could not update the document'), 'error');
            }
        } catch (error) {
            console.error('Error marking document as replaced:', error);
            addToast(t('Could not update the document'), 'error');
        } finally {
            setFileStatus(prev => ({
                ...prev,
                [fileId]: { ...prev[fileId], isMarking: false }
            }));
        }
    };


    const handleRetry = async (file: UploadedFile) => {
        setFileStatus(prev => ({ ...prev, [file.id]: { ...prev[file.id], isRetrying: true } }));
        try {
            const response = await apiFetch(`/api/v1/files/${file.id}/retry`, { method: 'POST' });
            if (response.ok) addToast(t('Reading {name} again.', { name: file.file_name }), 'success');
            else addToast(t('Could not try {name} again.', { name: file.file_name }), 'error');
            await loadUserFiles(filePagination.page, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
        } catch {
            addToast(t('Could not try {name} again.', { name: file.file_name }), 'error');
        } finally {
            setFileStatus(prev => ({ ...prev, [file.id]: { ...prev[file.id], isRetrying: false } }));
        }
    };

    const handlePageChange = useCallback((newPage: number) => {
        loadUserFiles(newPage, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
    }, [loadUserFiles, filePagination.pageSize, currentWorkspaceId]);

    const handlePageSizeChange = useCallback((newSize: number) => {
        loadUserFiles(1, newSize, currentWorkspaceId ?? ALL_WORKSPACES);
    }, [loadUserFiles, currentWorkspaceId]);

    const handleFileClick = (file: UploadedFile) => {
        // Propagate the click to the parent to open the file viewer.
        onFileClick(file);
    };

    const handleDeleteClick = (file: UploadedFile, e: React.MouseEvent) => {
        e.stopPropagation();
        setPendingDelete(file);
    };

    const confirmDelete = () => {
        const file = pendingDelete;
        setPendingDelete(null);
        if (!file) return;
        setFileStatus(prev => ({
            ...prev,
            [file.id]: { isDeleting: true }
        }));

        deleteFileFromContext(file.id, currentWorkspaceId ?? ALL_WORKSPACES);
    };

    const handleNextPage = () => {
        if (filePagination.page * filePagination.pageSize < filePagination.totalItems) {
            loadUserFiles(filePagination.page + 1, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
        }
    };

    const getStatusDisplay = (status: UploadedFile['status']) => {
        switch (status) {
            case 'processed':
                return { icon: <CheckCircle2 className="size-3.5 text-green-600" />, label: t('Ready') };
            case 'failed':
                return { icon: <XCircle className="size-3.5 text-destructive" />, label: t('Failed') };
            case 'uploaded':
                return { icon: <Upload className="size-3.5" />, label: t('Uploaded') };
            case 'extracting':
                return { icon: <Loader2 className="size-3.5 animate-spin" />, label: t('Extracting content...') };
            case 'embedding':
                return { icon: <Loader2 className="size-3.5 animate-spin" />, label: t('Generating embeddings...') };
            case 'storing':
                return { icon: <Loader2 className="size-3.5 animate-spin" />, label: t('Storing content...') };
            default:
                return { icon: <Loader2 className="size-3.5 animate-spin" />, label: t('Processing...') };
        }
    };

    return (
        <div className={`knowledgebase-container ${darkMode ? 'dark-mode' : ''}`}>
            <WorkspaceSelector darkMode={darkMode} onWorkspaceChange={handleWorkspaceChange} />
            <div className="knowledgebase-header">
                <h3><Library className="size-4" /> {t('Knowledge Base')}</h3>
            </div>
            {children}
            <div className="kb-header">
                <h4>{t('Your Files')}</h4>
            </div>
            <div className="file-status-legend">
                <p><span className="status-indicator processing"></span> {t('Processing')}</p>
                <p><span className="status-indicator ready"></span> {t('Ready')}</p>
                <p><span className="status-indicator failed"></span> {t('Failed')}</p>
            </div>
            {error && (
                <div className="error-message">
                    {t('Error loading files: {error}', { error: String(error) })}
                </div>
            )}
            <ul className="file-list">
                {isLoadingFiles && files.length === 0 && (
                    <li className="empty-file-list">
                        {t('Loading files...')}
                    </li>
                )}
                {!isLoadingFiles && files.length === 0 && (
                    <li className="empty-file-list">
                        {t('No files uploaded yet')}
                    </li>
                )}
                {files.length > 0 && (
                    files.map((currentFile: UploadedFile) => {

                        return (
                            <li key={currentFile.id} className={`file-item ${
                                currentFile.status === 'processed' ? 'processed-file' :
                                currentFile.status === 'failed' ? 'failed-file' :
                                currentFile.status === 'uploaded' ? 'uploaded-file' : 'processing-file'}${
                                currentFile.superseded_by_id ? ' replaced-file' : ''}`}>
                                <div className="file-item-header">
                                    <div className="file-info" onClick={() => handleFileClick(currentFile)}>
                                        <span className="file-icon">
                                            <FileText className="size-4" />
                                        </span>

                                        <span className="file-link">
                                            <span className="file-name">
                                                {currentFile.file_name.length > 30
                                                    ? currentFile.file_name.substring(0, 27) + '...'
                                                    : currentFile.file_name}
                                            </span>
                                            <span className="file-status">
                                                {(() => {
                                                    const { icon, label } = getStatusDisplay(currentFile.status);
                                                    return <>{icon} {label}</>;
                                                })()}
                                            </span>
                                            {currentFile.status === 'failed' && currentFile.problem && (
                                                <span className="file-problem">{t(currentFile.problem)}</span>
                                            )}
                                            {/* Say why this document is never
                                                cited. Without it the row looks
                                                healthy and silently answers
                                                nothing. */}
                                            {currentFile.superseded_by_id && (
                                                <span className="file-replaced-badge" title={t('Replaced by a newer document, so it is not used in answers')}>
                                                    <Archive className="size-3" /> {t('Replaced')}
                                                </span>
                                            )}
                                        </span>

                                        <div className="file-actions">
                                        {workspaces.length > 1 && (
                                            <DropdownMenu>
                                                <DropdownMenuTrigger asChild>
                                                    <Button
                                                        variant="ghost"
                                                        size="icon-sm"
                                                        onClick={(e) => e.stopPropagation()}
                                                        disabled={fileStatus[currentFile.id]?.isMoving || false}
                                                        title={t('Move to workspace')}
                                                    >
                                                        {fileStatus[currentFile.id]?.isMoving
                                                            ? <Loader2 className="size-3.5 animate-spin" />
                                                            : <FolderInput className="size-3.5" />}
                                                    </Button>
                                                </DropdownMenuTrigger>
                                                <DropdownMenuContent align="end" onClick={(e) => e.stopPropagation()}>
                                                    <DropdownMenuLabel>{t('Move to')}</DropdownMenuLabel>
                                                    {workspaces
                                                        .filter(ws => ws.id !== currentWorkspaceId)
                                                        .map(workspace => (
                                                            <DropdownMenuItem
                                                                key={workspace.id}
                                                                onClick={(e) => {
                                                                    e.stopPropagation();
                                                                    handleMoveFile(currentFile.id, workspace.id);
                                                                }}
                                                            >
                                                                <FolderInput className="size-3.5" />
                                                                {workspace.name}
                                                            </DropdownMenuItem>
                                                        ))}
                                                </DropdownMenuContent>
                                            </DropdownMenu>
                                        )}
                                        {/* Which document is current is a
                                            document-management act, so it is
                                            held to the same capability as
                                            deleting one. Staff ask questions. */}
                                        {canManageDocuments && (
                                            currentFile.superseded_by_id ? (
                                                <Button
                                                    variant="ghost"
                                                    size="icon-sm"
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        handleSupersede(currentFile.id, null);
                                                    }}
                                                    disabled={fileStatus[currentFile.id]?.isMarking || false}
                                                    title={t('Use this document in answers again')}
                                                >
                                                    {fileStatus[currentFile.id]?.isMarking
                                                        ? <Loader2 className="size-3.5 animate-spin" />
                                                        : <RotateCcw className="size-3.5" />}
                                                </Button>
                                            ) : files.length > 1 && (
                                                <DropdownMenu>
                                                    <DropdownMenuTrigger asChild>
                                                        <Button
                                                            variant="ghost"
                                                            size="icon-sm"
                                                            onClick={(e) => e.stopPropagation()}
                                                            disabled={fileStatus[currentFile.id]?.isMarking || false}
                                                            title={t('Mark as replaced by a newer document')}
                                                        >
                                                            {fileStatus[currentFile.id]?.isMarking
                                                                ? <Loader2 className="size-3.5 animate-spin" />
                                                                : <Archive className="size-3.5" />}
                                                        </Button>
                                                    </DropdownMenuTrigger>
                                                    <DropdownMenuContent align="end" onClick={(e) => e.stopPropagation()}>
                                                        <DropdownMenuLabel>{t('Replaced by')}</DropdownMenuLabel>
                                                        {files
                                                            .filter(f => f.id !== currentFile.id && !f.superseded_by_id)
                                                            .map(f => (
                                                                <DropdownMenuItem
                                                                    key={f.id}
                                                                    onClick={(e) => {
                                                                        e.stopPropagation();
                                                                        handleSupersede(currentFile.id, f.id);
                                                                    }}
                                                                >
                                                                    <FileText className="size-3.5" />
                                                                    {f.file_name.length > 28
                                                                        ? f.file_name.substring(0, 25) + '...'
                                                                        : f.file_name}
                                                                </DropdownMenuItem>
                                                            ))}
                                                    </DropdownMenuContent>
                                                </DropdownMenu>
                                            )
                                        )}
                                        {canManageDocuments && currentFile.status === 'failed' && (
                                            <Button
                                                variant="ghost"
                                                size="icon-sm"
                                                onClick={(e) => { e.stopPropagation(); handleRetry(currentFile); }}
                                                disabled={fileStatus[currentFile.id]?.isRetrying || false}
                                                title={t('Try again')}
                                                aria-label={t('Try again')}
                                            >
                                                {fileStatus[currentFile.id]?.isRetrying
                                                    ? <Loader2 className="size-3.5 animate-spin" />
                                                    : <RotateCcw className="size-3.5" />}
                                            </Button>
                                        )}
                                        {/* Deleting is restricted to the file's
                                            uploader, so for staff this button
                                            could only ever return 404. */}
                                        {canManageDocuments && (
                                            <Button
                                                variant="ghost"
                                                size="icon-sm"
                                                onClick={(e) => {
                                                    e.stopPropagation();
                                                    handleDeleteClick(currentFile, e);
                                                }}
                                                disabled={fileStatus[currentFile.id]?.isDeleting || false}
                                                title={t('Delete file')}
                                            >
                                                {fileStatus[currentFile.id]?.isDeleting
                                                    ? <Loader2 className="size-3.5 animate-spin" />
                                                    : <Trash2 className="size-3.5" />}
                                            </Button>
                                        )}
                                    </div>
                                    </div>
                                </div>
                            </li>
                        );
                    })
                )}
            </ul>



            <div className="kb-help-text">
                {canManageDocuments ? (
                    <>
                        <p>{t('Add documents, recordings or links at the top of this column.')}</p>
                        <p>{t('Processing happens automatically in the background.')}</p>
                        <p>{t('Files are ready when marked with a ✓.')}</p>
                    </>
                ) : (
                    <>
                        <p>{t('These are your team\'s shared documents.')}</p>
                        <p>{t('Ask a question in the chat and answers will cite them.')}</p>
                        <p>{t('Your workspace owner manages what\'s here.')}</p>
                    </>
                )}
            </div>

            <div className="kb-pagination-controls">
                <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handlePageChange(filePagination.page - 1)}
                    disabled={filePagination.page <= 1}
                >
                    <ChevronLeft className="size-3.5" /> {t('Prev')}
                </Button>
                <span className="kb-pagination-label">
                    {t('Page {page} of {pages}', { page: filePagination.page, pages: Math.ceil(filePagination.totalItems / filePagination.pageSize) || 1 })}
                </span>
                <Button
                    variant="outline"
                    size="sm"
                    onClick={() => handlePageChange(filePagination.page + 1)}
                    disabled={filePagination.page * filePagination.pageSize >= filePagination.totalItems}
                >
                    {t('Next')} <ChevronRight className="size-3.5" />
                </Button>
                <Select
                    value={String(filePagination.pageSize)}
                    onValueChange={(value) => handlePageSizeChange(Number(value))}
                >
                    <SelectTrigger size="sm" className="w-auto min-w-28">
                        <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                        <SelectItem value="10">{t('{count} / page', { count: 10 })}</SelectItem>
                        <SelectItem value="25">{t('{count} / page', { count: 25 })}</SelectItem>
                        <SelectItem value="50">{t('{count} / page', { count: 50 })}</SelectItem>

                    </SelectContent>
                </Select>
            </div>

            <ConfirmDialog
                open={pendingDelete !== null}
                title={pendingDelete ? t('Delete {name}?', { name: pendingDelete.file_name }) : t('Delete this document?')}
                description={t('The document and everything extracted from it will be removed, and answers will no longer cite it. This cannot be undone.')}
                confirmLabel={t('Delete')}
                destructive
                onConfirm={confirmDelete}
                onCancel={() => setPendingDelete(null)}
            />
        </div>
    );
};

export default React.memo(KnowledgeBaseComponent);
