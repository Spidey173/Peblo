import { useState, useEffect, useCallback, useRef } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import {
  useNote,
  useNoteIndexingStatus,
  useUpdateNote,
  useDeleteNote,
  useToggleShare,
} from '@/hooks/useNotes'
import { useTags, useCreateTag } from '@/hooks/useTags'
import { useGenerateAI } from '@/hooks/useAI'
import { useDebounce } from '@/hooks/useDebounce'
import { exportNoteAsMarkdown } from '@/utils/exportNote'
import { Check, Copy, ExternalLink, FileText } from 'lucide-react'
import MarkdownView from '@/components/shared/MarkdownView'
import ConflictModal from '@/components/notes/ConflictModal'
import EditorToolbar from '@/components/notes/EditorToolbar'
import EditorFormattingBar from '@/components/notes/EditorFormattingBar'
import AICatalystPanel from '@/components/notes/AICatalystPanel'
import { aiApi } from '@/services/api'
import toast from 'react-hot-toast'

export default function NoteEditorPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { data: note, isLoading, isError } = useNote(id)
  const { data: indexingJob } = useNoteIndexingStatus(id)
  const { data: tags = [] } = useTags()
  const updateNote = useUpdateNote()
  const deleteNote = useDeleteNote()
  const toggleShare = useToggleShare()
  const generateAI = useGenerateAI()
  const createTag = useCreateTag()

  const [title, setTitle] = useState('')
  const [content, setContent] = useState('')
  const [savedStatus, setSavedStatus] = useState('saved')
  const [viewMode, setViewMode] = useState('edit')
  const [copiedShare, setCopiedShare] = useState(false)
  const [aiPanelOpen, setAiPanelOpen] = useState(false)
  const [aiResult, setAiResult] = useState(null)
  const [activeAiMode, setActiveAiMode] = useState('insights')
  const [customPrompt, setCustomPrompt] = useState('')
  const [conflictModalOpen, setConflictModalOpen] = useState(false)
  const [conflictData, setConflictData] = useState(null)
  const [isStreaming, setIsStreaming] = useState(false)
  const [streamingContent, setStreamingContent] = useState('')

  const textareaRef = useRef(null)
  const titleInputRef = useRef(null)
  const initialLoadRef = useRef(true)
  const streamAbortRef = useRef(null)

  const stateRef = useRef({ title: '', content: '', version: 1, isDirty: false, id: null })
  const updateNoteRef = useRef(updateNote)

  useEffect(() => {
    updateNoteRef.current = updateNote
  }, [updateNote])

  useEffect(() => {
    if (note && (initialLoadRef.current || stateRef.current.id !== note.id)) {
      setTitle(note.title || '')
      setContent(note.content || '')
      stateRef.current = {
        title: note.title || '',
        content: note.content || '',
        version: note.version || 1,
        isDirty: false,
        id: note.id,
      }
      initialLoadRef.current = false
      if ((note.title === 'Untitled Note' || note.title === 'Untitled Fragment') && !note.content) {
        setTimeout(() => {
          titleInputRef.current?.focus()
          titleInputRef.current?.select()
        }, 100)
      }
    }
  }, [note])

  useEffect(() => {
    initialLoadRef.current = true
    return () => {
      streamAbortRef.current?.abort()
    }
  }, [id])

  // Flush unsaved changes on unmount / beforeunload (passing version for OCC safety)
  useEffect(() => {
    const flushDirty = () => {
      if (stateRef.current.isDirty && stateRef.current.id) {
        updateNoteRef.current.mutate({
          id: stateRef.current.id,
          data: {
            title: stateRef.current.title,
            content: stateRef.current.content,
            version: stateRef.current.version,
          },
        })
        stateRef.current.isDirty = false
      }
    }
    window.addEventListener('beforeunload', flushDirty)
    return () => {
      window.removeEventListener('beforeunload', flushDirty)
      flushDirty()
    }
  }, [id])

  useEffect(() => {
    const textarea = textareaRef.current
    if (textarea) {
      textarea.style.height = 'auto'
      textarea.style.height = Math.max(450, textarea.scrollHeight) + 'px'
    }
  }, [content, viewMode])

  const handleConflictResolve = async (resolved) => {
    setConflictModalOpen(false)
    setTitle(resolved.title)
    setContent(resolved.content)
    stateRef.current.title = resolved.title
    stateRef.current.content = resolved.content
    stateRef.current.version = resolved.version

    if (resolved.discardLocal) {
      stateRef.current.isDirty = false
      setSavedStatus('saved')
      toast.success('Loaded server version')
      return
    }

    try {
      const updated = await updateNoteRef.current.mutateAsync({
        id,
        data: { title: resolved.title, content: resolved.content, version: resolved.version },
      })
      stateRef.current.version = updated.version
      stateRef.current.isDirty = false
      setSavedStatus('saved')
      toast.success('Conflict resolved and saved!')
    } catch {
      toast.error('Failed to resolve conflict')
    }
  }

  const saveNow = useCallback(async () => {
    if (!id) return
    setSavedStatus('saving')
    try {
      const updated = await updateNoteRef.current.mutateAsync({
        id,
        data: {
          title: stateRef.current.title,
          content: stateRef.current.content,
          version: stateRef.current.version,
        },
      })
      stateRef.current.version = updated.version
      stateRef.current.isDirty = false
      setSavedStatus('saved')
    } catch (err) {
      setSavedStatus('error')
      if (err.response?.status === 409) {
        setConflictData(err.response.data?.detail)
        setConflictModalOpen(true)
      }
    }
  }, [id])

  useEffect(() => {
    const handler = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 's') {
        e.preventDefault()
        saveNow()
      }
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [saveNow])

  const debouncedSave = useDebounce(() => {
    if (!id) return
    setSavedStatus('saving')
    updateNoteRef.current.mutate(
      {
        id,
        data: {
          title: stateRef.current.title,
          content: stateRef.current.content,
          version: stateRef.current.version,
        },
      },
      {
        onSuccess: (updated) => {
          setSavedStatus('saved')
          stateRef.current.version = updated.version
          stateRef.current.isDirty = false
        },
        onError: (err) => {
          setSavedStatus('error')
          if (err.response?.status === 409) {
            setConflictData(err.response.data?.detail)
            setConflictModalOpen(true)
          }
        },
      }
    )
  }, 800)

  const handleTitleChange = (e) => {
    const val = e.target.value
    setTitle(val)
    stateRef.current.title = val
    stateRef.current.isDirty = true
    setSavedStatus('saving')
    debouncedSave()
  }

  const handleContentChange = (e) => {
    const val = e.target.value
    setContent(val)
    stateRef.current.content = val
    stateRef.current.isDirty = true
    setSavedStatus('saving')
    debouncedSave()
  }

  const insertFormatting = (prefix, suffix = '', defaultText = '') => {
    const textarea = textareaRef.current
    if (!textarea) return
    const start = textarea.selectionStart
    const end = textarea.selectionEnd
    const selected = content.slice(start, end) || defaultText
    const newContent = content.slice(0, start) + `${prefix}${selected}${suffix}` + content.slice(end)
    setContent(newContent)
    stateRef.current.content = newContent
    stateRef.current.isDirty = true
    debouncedSave()
    setTimeout(() => {
      textarea.focus()
      textarea.setSelectionRange(start + prefix.length, start + prefix.length + selected.length)
    }, 10)
  }

  const handleKeyDown = (e) => {
    if (e.key === 'Tab') {
      e.preventDefault()
      const textarea = e.currentTarget
      const start = textarea.selectionStart
      const end = textarea.selectionEnd
      const val = textarea.value
      const updated = val.slice(0, start) + '  ' + val.slice(end)
      setContent(updated)
      stateRef.current.content = updated
      stateRef.current.isDirty = true
      debouncedSave()
      setTimeout(() => {
        textarea.selectionStart = textarea.selectionEnd = start + 2
      }, 0)
    }
  }

  const handleToggleTask = (lineIndex, newChecked) => {
    const lines = content.split('\n')
    if (lines[lineIndex] !== undefined) {
      lines[lineIndex] = lines[lineIndex].replace(
        /^([-*]\s+\[)([ xX])(\]\s+.*)$/,
        `$1${newChecked ? 'x' : ' '}$3`
      )
      const newContent = lines.join('\n')
      setContent(newContent)
      stateRef.current.content = newContent
      stateRef.current.isDirty = true
      saveNow()
    }
  }

  const handleGenerateAI = async (mode = 'insights', force = false, prompt = '') => {
    if (!content || content.trim().length < 20) {
      toast.error('Add at least 20 characters of content before running AI')
      return
    }
    setActiveAiMode(mode)
    setAiPanelOpen(true)
    try {
      const res = await generateAI.mutateAsync({
        note_id: id,
        force_regenerate: force,
        mode,
        custom_prompt: prompt || undefined,
      })
      setAiResult(res)
    } catch {
      // Handled by hook
    }
  }

  const handleStreamAI = async (mode = 'insights', prompt = '') => {
    if (!content || content.trim().length < 10) {
      toast.error('Add at least 10 characters before streaming AI synthesis')
      return
    }
    streamAbortRef.current?.abort()
    const controller = new AbortController()
    streamAbortRef.current = controller

    setActiveAiMode(mode)
    setAiPanelOpen(true)
    setIsStreaming(true)
    setStreamingContent('')

    await aiApi.stream(
      { note_id: id, mode, custom_prompt: prompt || customPrompt || undefined, signal: controller.signal },
      (token) => setStreamingContent((prev) => prev + token),
      () => setIsStreaming(false),
      (err) => {
        setIsStreaming(false)
        toast.error(err || 'Stream interrupted')
      }
    )
  }

  const handleCancelStream = () => {
    streamAbortRef.current?.abort()
    setIsStreaming(false)
  }

  const handleCreateTag = async (name) => {
    const FORGE_COLORS = ['#FF3815', '#FF8A00', '#FFB300', '#E01E00', '#FF5722', '#27C974', '#3B82F6']
    const color = FORGE_COLORS[Math.floor(Math.random() * FORGE_COLORS.length)]
    try {
      const tag = await createTag.mutateAsync({ name, color })
      const currentTagIds = (note?.tags || []).map((t) => t.id)
      if (!currentTagIds.includes(tag.id)) {
        updateNote.mutate({ id, data: { tag_ids: [...currentTagIds, tag.id] } })
      }
    } catch {
      toast.error('Failed to link tag')
    }
  }

  if (isLoading) return <NoteEditorSkeleton />
  if (isError || !note) {
    return (
      <div className="flex items-center justify-center h-full">
        <div className="text-center animate-fade-in p-8 card max-w-sm mx-auto">
          <div className="w-12 h-12 rounded bg-obsidian-800 border border-obsidian-750 flex items-center justify-center mx-auto mb-4 text-magma">
            <FileText size={22} />
          </div>
          <p className="text-ash-300 font-mono text-sm">Note not found</p>
          <button onClick={() => navigate('/notes')} className="btn-secondary mt-4 text-xs font-mono">
            Return to Notes
          </button>
        </div>
      </div>
    )
  }

  const ai = aiResult || note.ai_generation
  const shareUrl = `${window.location.origin}/share/${note.share_token}`
  const wordCount = (content || '').split(/\s+/).filter(Boolean).length

  return (
    <div className="h-full flex flex-col max-w-5xl mx-auto px-2 sm:px-4">
      <EditorToolbar
        note={note}
        tags={tags}
        savedStatus={savedStatus}
        viewMode={viewMode}
        isGeneratingAI={generateAI.isPending}
        onBack={() => navigate('/notes')}
        onViewModeChange={setViewMode}
        onGenerateAI={() => handleGenerateAI('insights', false)}
        onExport={() => {
          exportNoteAsMarkdown(title, content)
          toast.success('Markdown file exported!')
        }}
        onToggleTag={(tagId) => {
          const currentTagIds = note.tags.map((t) => t.id)
          const next = currentTagIds.includes(tagId)
            ? currentTagIds.filter((i) => i !== tagId)
            : [...currentTagIds, tagId]
          updateNote.mutate({ id, data: { tag_ids: next } })
        }}
        onCreateTag={handleCreateTag}
        onTogglePin={() => {
          updateNote.mutate({ id: note.id, data: { is_pinned: !note.is_pinned } })
          toast.success(note.is_pinned ? 'Note unpinned' : 'Note pinned to top')
        }}
        onToggleShare={() => toggleShare.mutate(note.id)}
        onArchive={() => {
          updateNote.mutate({ id: note.id, data: { is_archived: !note.is_archived } })
          toast.success(note.is_archived ? 'Note restored' : 'Note archived')
        }}
        onDelete={async () => {
          if (!confirm('Permanently delete this note?')) return
          await deleteNote.mutateAsync(note.id)
          navigate('/notes')
        }}
      />

      {note.is_public && note.share_token && (
        <div className="mx-2 sm:mx-6 mt-3 flex items-center gap-3 px-4 py-2 rounded-md bg-obsidian-900 border border-emerald-500/30 shadow-magma-sm animate-slide-up">
          <ExternalLink size={14} className="text-emerald-400 shrink-0" />
          <span className="text-xs text-ash-300 flex-1 truncate font-mono">{shareUrl}</span>
          <button
            onClick={() => {
              navigator.clipboard.writeText(shareUrl)
              setCopiedShare(true)
              toast.success('Public link copied!')
              setTimeout(() => setCopiedShare(false), 2000)
            }}
            className="btn-sm bg-emerald-500/15 text-emerald-400 hover:bg-emerald-500/25 border border-emerald-500/30 rounded font-mono text-[11px] gap-1.5 shrink-0"
          >
            {copiedShare ? <Check size={12} /> : <Copy size={12} />}
            {copiedShare ? 'COPIED' : 'COPY LINK'}
          </button>
        </div>
      )}

      {note.tags.length > 0 && (
        <div className="flex items-center gap-2 px-3 sm:px-6 mt-3 flex-wrap">
          {note.tags.map((tag) => (
            <span
              key={tag.id}
              className="badge text-[10px] font-mono py-0.5 px-2"
              style={{
                background: `${tag.color || '#FF3815'}18`,
                color: tag.color || '#FF5722',
                border: `1px solid ${tag.color || '#FF3815'}40`,
              }}
            >
              #{tag.name}
            </span>
          ))}
        </div>
      )}

      <div className="flex-1 overflow-y-auto px-3 sm:px-6 py-4 flex flex-col gap-3">
        <input
          ref={titleInputRef}
          value={title}
          onChange={handleTitleChange}
          placeholder="Untitled Note"
          aria-label="Note title"
          className="w-full bg-transparent text-2xl sm:text-3xl font-display font-bold text-ash-100 placeholder-ash-700 outline-none leading-tight tracking-tight [html:not(.dark)_&]:text-[#1E1916]"
          id="note-title-input"
        />

        <EditorFormattingBar
          updatedAt={note?.updated_at}
          wordCount={wordCount}
          viewMode={viewMode}
          indexingJob={indexingJob}
          onInsertFormatting={insertFormatting}
        />

        {viewMode === 'edit' && (
          <textarea
            ref={textareaRef}
            value={content}
            onChange={handleContentChange}
            onKeyDown={handleKeyDown}
            placeholder="Write your notes here (Markdown supported)..."
            aria-label="Note content"
            className="note-editor flex-1 min-h-[450px] font-sans text-base leading-relaxed tracking-normal"
            style={{ resize: 'none' }}
            id="note-content-textarea"
          />
        )}

        {viewMode === 'preview' && (
          <div className="card p-6 min-h-[450px] border-obsidian-750 bg-obsidian-900/50">
            <MarkdownView content={content} onToggleTask={handleToggleTask} editable={true} />
          </div>
        )}

        {viewMode === 'split' && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 flex-1 min-h-[450px]">
            <textarea
              ref={textareaRef}
              value={content}
              onChange={handleContentChange}
              onKeyDown={handleKeyDown}
              placeholder="Write your notes here (Markdown supported)..."
              aria-label="Note content"
              className="note-editor h-full min-h-[450px] font-sans text-sm leading-relaxed p-3 bg-obsidian-950/60 rounded border border-obsidian-750"
              style={{ resize: 'none' }}
            />
            <div className="card p-4 min-h-[450px] overflow-y-auto border-obsidian-750 bg-obsidian-900/40">
              <div className="text-[10px] font-mono uppercase tracking-widest text-ash-600 mb-3 border-b border-obsidian-800 pb-1">
                Live Preview
              </div>
              <MarkdownView content={content} onToggleTask={handleToggleTask} editable={true} />
            </div>
          </div>
        )}
      </div>

      <AICatalystPanel
        isOpen={aiPanelOpen}
        activeMode={activeAiMode}
        customPrompt={customPrompt}
        onCustomPromptChange={setCustomPrompt}
        isGenerating={generateAI.isPending}
        generateError={
          generateAI.isError
            ? generateAI.error?.response?.data?.detail || 'AI synthesis failed. Check provider configuration.'
            : null
        }
        ai={ai}
        isStreaming={isStreaming}
        streamingContent={streamingContent}
        onClose={() => setAiPanelOpen(false)}
        onGenerate={handleGenerateAI}
        onStream={handleStreamAI}
        onCancelStream={handleCancelStream}
        onClearStream={() => setStreamingContent('')}
        onAppendText={(addition, msg) => {
          const newContent = content + addition
          setContent(newContent)
          stateRef.current.content = newContent
          stateRef.current.isDirty = true
          saveNow()
          toast.success(msg)
        }}
        onReplaceContent={(newContent, msg) => {
          setContent(newContent)
          stateRef.current.content = newContent
          stateRef.current.isDirty = true
          saveNow()
          toast.success(msg)
        }}
        onApplyTitle={(newTitle) => {
          setTitle(newTitle)
          stateRef.current.title = newTitle
          stateRef.current.isDirty = true
          saveNow()
          toast.success('Title applied to note!')
        }}
      />

      <ConflictModal
        isOpen={conflictModalOpen}
        conflictData={conflictData}
        localTitle={title}
        localContent={content}
        onResolve={handleConflictResolve}
        onClose={() => setConflictModalOpen(false)}
      />
    </div>
  )
}

function NoteEditorSkeleton() {
  return (
    <div className="h-full flex flex-col max-w-4xl mx-auto px-6 py-8 gap-4">
      <div className="h-10 w-2/3 rounded bg-obsidian-850 animate-pulse border border-obsidian-750" />
      <div className="h-4 w-1/3 rounded bg-obsidian-850 animate-pulse border border-obsidian-750" />
      <div className="h-px bg-obsidian-750 my-2" />
      <div className="h-64 rounded bg-obsidian-850 animate-pulse border border-obsidian-750" />
    </div>
  )
}
