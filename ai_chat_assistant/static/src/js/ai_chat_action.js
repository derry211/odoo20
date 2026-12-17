/** @odoo-module **/

import { Component, markup, onMounted, onWillStart, proxy, signal, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { rpc } from "@web/core/network/rpc";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const IMAGE_TYPES = ["image/jpeg", "image/png", "image/gif", "image/webp"];

function escapeHtml(value) {
    return String(value || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function stripHtml(value) {
    const text = String(value || "");
    if (!text.includes("<")) {
        return text;
    }
    const div = document.createElement("div");
    div.innerHTML = text;
    return div.textContent || div.innerText || "";
}

function renderInline(escaped) {
    const codes = [];
    let text = escaped.replace(/`([^`\n]+)`/g, (match, code) => {
        const idx = codes.length;
        codes.push("<code>" + code + "</code>");
        return "\u0000C" + idx + "\u0000";
    });
    text = text.replace(
        /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
        '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
    );
    text = text.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
    text = text.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
    text = text.replace(/_\b([^_\n]+)\b_/g, "<em>$1</em>");
    text = text.replace(
        /(https?:\/\/[^\s<]+[^\s<.,;:!?)])/g,
        '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>'
    );
    text = text.replace(/\u0000C(\d+)\u0000/g, (match, idx) => codes[Number(idx)]);
    return text;
}

function renderMarkdown(source) {
    if (!source) {
        return markup("");
    }
    let text = String(source).replace(/\r\n/g, "\n").replace(/\u0000/g, "");
    const codeBlocks = [];
    text = text.replace(/```([\w+-]*)\n?([\s\S]*?)```/g, (match, lang, code) => {
        const idx = codeBlocks.length;
        const cls = lang ? ' class="language-' + escapeHtml(lang) + '"' : "";
        codeBlocks.push("<pre><code" + cls + ">" + escapeHtml(code.replace(/\n$/, "")) + "</code></pre>");
        return "\n\u0000B" + idx + "\u0000\n";
    });

    const lines = text.split("\n");
    const html = [];
    let paragraph = [];
    let listType = null;
    const inline = (value) => renderInline(escapeHtml(value));

    const flushParagraph = () => {
        if (paragraph.length) {
            html.push("<p>" + paragraph.map(inline).join("<br>") + "</p>");
            paragraph = [];
        }
    };
    const closeList = () => {
        if (listType) {
            html.push("</" + listType + ">");
            listType = null;
        }
    };

    for (const rawLine of lines) {
        const line = rawLine.replace(/\s+$/, "");
        const blockMatch = line.match(/^\u0000B(\d+)\u0000$/);
        if (blockMatch) {
            flushParagraph();
            closeList();
            html.push(codeBlocks[Number(blockMatch[1])]);
            continue;
        }
        if (!line.trim()) {
            flushParagraph();
            closeList();
            continue;
        }
        const heading = line.match(/^(#{1,6})\s+(.*)$/);
        if (heading) {
            flushParagraph();
            closeList();
            const level = Math.min(heading[1].length + 1, 6);
            html.push("<h" + level + ">" + inline(heading[2]) + "</h" + level + ">");
            continue;
        }
        const quote = line.match(/^>\s?(.*)$/);
        if (quote) {
            flushParagraph();
            closeList();
            html.push("<blockquote>" + inline(quote[1]) + "</blockquote>");
            continue;
        }
        const ul = line.match(/^\s*[-*+]\s+(.*)$/);
        const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
        if (ul || ol) {
            flushParagraph();
            const wanted = ul ? "ul" : "ol";
            if (listType !== wanted) {
                closeList();
                listType = wanted;
                html.push("<" + wanted + ">");
            }
            html.push("<li>" + inline((ul || ol)[1]) + "</li>");
            continue;
        }
        if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) {
            flushParagraph();
            closeList();
            html.push("<hr>");
            continue;
        }
        closeList();
        paragraph.push(line);
    }
    flushParagraph();
    closeList();
    return markup(html.join(""));
}

function guessCategory(name, mimetype) {
    const lower = String(name || "").toLowerCase();
    const mt = String(mimetype || "").toLowerCase();
    if (IMAGE_TYPES.includes(mt) || /\.(jpe?g|png|gif|webp)$/.test(lower)) {
        return "image";
    }
    if (mt.startsWith("video/") || /\.(mp4|m4v|mov|webm|mkv|avi|mpg|mpeg|wmv|flv|3gp|ogv)$/.test(lower)) {
        return "video";
    }
    if (mt.startsWith("audio/") || /\.(mp3|wav|m4a|aac|ogg|oga|opus|flac)$/.test(lower)) {
        return "audio";
    }
    if (/\.(zip|tar|tgz|gz|rar|7z)$/.test(lower) || mt.includes("zip") || mt.includes("compressed")) {
        return "archive";
    }
    if (/\.pdf$/.test(lower) || mt === "application/pdf") {
        return "pdf";
    }
    if (/\.(docx?|odt|rtf)$/.test(lower) || mt.includes("word")) {
        return "document";
    }
    if (/\.(xlsx?|ods)$/.test(lower) || mt.includes("sheet") || mt.includes("excel")) {
        return "spreadsheet";
    }
    if (/\.(pptx?|odp)$/.test(lower) || mt.includes("presentation") || mt.includes("powerpoint")) {
        return "presentation";
    }
    if (/\.csv$/.test(lower)) {
        return "spreadsheet";
    }
    if (/\.(txt|md|markdown|log)$/.test(lower) || mt.startsWith("text/")) {
        return "text";
    }
    if (/\.(json|xml|ya?ml)$/.test(lower)) {
        return "data";
    }
    return "other";
}

function fileIcon(category) {
    const icons = {
        image: "image",
        video: "movie",
        audio: "audiotrack",
        archive: "folder_zip",
        pdf: "picture_as_pdf",
        document: "description",
        spreadsheet: "table_chart",
        presentation: "slideshow",
        text: "article",
        code: "code",
        data: "data_object",
    };
    return icons[category] || "insert_drive_file";
}

export class AiChatAction extends Component {
    static template = "ai_chat_assistant.ChatAction";
    props = useProps(standardActionServiceProps);

    setup() {
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.scrollRef = signal.ref();
        this.textareaRef = signal.ref();
        this.fileInputRef = signal.ref();
        this.draft = signal("");

        this.state = proxy({
            sessions: [],
            activeSessionId: null,
            messages: [],
            loadingSessions: true,
            loadingMessages: false,
            sending: false,
            pendingAttachments: [],
            error: "",
            sidebarOpen: false,
            copiedId: null,
            dragActive: false,
            limits: {
                max_file_mb: 20,
                max_image_mb: 5,
                max_video_mb: 100,
                max_files: 8,
            },
        });

        onWillStart(async () => {
            await Promise.all([this.loadConfig(), this.loadSessions()]);
        });
        onMounted(() => {
            this.focusInput();
        });
    }

    get suggestions() {
        return [
            "Buatkan file laporan.docx tentang rencana proyek",
            "Buatkan file Excel data penjualan bulanan",
            "Buatkan presentasi PPTX tentang profil perusahaan",
            "Buatkan file PDF surat resmi",
            "Jelaskan isi dokumen yang saya unggah",
            "Kompres file-file ini menjadi satu ZIP",
            "Ekstrak arsip ZIP yang saya unggah",
        ];
    }

    get activeSession() {
        return this.state.sessions.find((session) => session.id === this.state.activeSessionId) || null;
    }

    get activeSessionName() {
        return this.activeSession ? this.activeSession.name : "New Chat";
    }

    get hasMessages() {
        return this.state.messages.length > 0;
    }

    get canSend() {
        return (
            !this.state.sending &&
            (Boolean(this.draft().trim()) || this.state.pendingAttachments.length > 0)
        );
    }

    async loadConfig() {
        try {
            const config = await rpc("/ai_chat_assistant/config");
            if (config) {
                this.state.limits = {
                    max_file_mb: config.max_file_mb || 20,
                    max_image_mb: config.max_image_mb || 5,
                    max_video_mb: config.max_video_mb || 100,
                    max_files: config.max_files || 8,
                };
            }
        } catch (error) {
            // Keep default limits if configuration cannot be loaded.
        }
    }

    async loadSessions(selectId = null) {
        this.state.loadingSessions = true;
        try {
            const sessions = (await rpc("/ai_chat_assistant/sessions")) || [];
            this.state.sessions = sessions;
            const defaultId = this.props.action?.context?.default_session_id;
            let targetId = selectId || defaultId;
            if (targetId && !sessions.some((s) => s.id === targetId)) {
                targetId = null;
            }
            if (!targetId && sessions.length) {
                targetId = sessions[0].id;
            }
            if (targetId) {
                if (targetId === this.state.activeSessionId && this.state.messages.length) {
                    // Already displayed.
                } else {
                    await this.selectSession(targetId, false);
                }
            } else {
                this.clearActiveSession(false);
            }
        } catch (error) {
            this.state.error = this.formatError(error);
        } finally {
            this.state.loadingSessions = false;
        }
    }

    clearActiveSession(closeSidebar = true) {
        this.state.activeSessionId = null;
        this.state.messages = [];
        this.draft.set("");
        this.state.pendingAttachments = [];
        this.state.error = "";
        if (closeSidebar) {
            this.state.sidebarOpen = false;
        }
        this.focusInput();
    }

    async selectSession(sessionId, closeSidebar = true) {
        if (this.state.sending) {
            return;
        }
        this.state.activeSessionId = sessionId;
        this.state.loadingMessages = true;
        this.state.error = "";
        this.state.pendingAttachments = [];
        this.draft.set("");
        if (closeSidebar) {
            this.state.sidebarOpen = false;
        }
        try {
            const data = await rpc("/ai_chat_assistant/messages", { session_id: sessionId });
            this.state.messages = data.messages || [];
            if (data.session) {
                this.updateSessionInList(data.session);
            }
            this.scrollToBottom();
        } catch (error) {
            this.state.error = this.formatError(error);
        } finally {
            this.state.loadingMessages = false;
        }
    }

    newChat() {
        if (this.state.sending) {
            return;
        }
        this.clearActiveSession(true);
    }

    async deleteSession(session, event) {
        event?.stopPropagation();
        if (this.state.sending) {
            return;
        }
        if (!window.confirm(`Hapus sesi "${session.name}"? Semua pesan pada sesi ini akan dihapus.`)) {
            return;
        }
        try {
            await rpc("/ai_chat_assistant/session/delete", { session_id: session.id });
            this.state.sessions = this.state.sessions.filter((s) => s.id !== session.id);
            if (this.state.activeSessionId === session.id) {
                if (this.state.sessions.length) {
                    await this.selectSession(this.state.sessions[0].id, false);
                } else {
                    this.clearActiveSession(false);
                }
            }
        } catch (error) {
            this.state.error = this.formatError(error);
        }
    }

    updateSessionInList(session) {
        const others = this.state.sessions.filter((s) => s.id !== session.id);
        this.state.sessions = [session, ...others];
    }

    useSuggestion(text) {
        this.draft.set(text);
        this.focusInput();
    }

    openFilePicker() {
        if (this.state.sending) {
            return;
        }
        this.fileInputRef()?.click();
    }

    async onFileChange(event) {
        const files = Array.from(event.target.files || []);
        event.target.value = "";
        await this.addFiles(files);
    }

    readFile(file, preview) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = () => {
                const dataUrl = String(reader.result || "");
                const base64 = dataUrl.split(",", 2)[1] || "";
                resolve({
                    localId: "p-" + Date.now() + "-" + Math.random().toString(36).slice(2, 8),
                    name: file.name || "file",
                    mimetype: file.type || "",
                    data: base64,
                    size: file.size,
                    category: guessCategory(file.name, file.type),
                    preview: preview ? dataUrl : "",
                    is_image: preview,
                });
            };
            reader.onerror = () => reject(new Error(`Gagal membaca file "${file.name}".`));
            reader.readAsDataURL(file);
        });
    }

    async addFiles(files) {
        if (!files.length) {
            return;
        }
        const current = this.state.pendingAttachments || [];
        const limits = this.state.limits;
        let slots = Math.max(0, limits.max_files - current.length);
        const accepted = [];
        const errors = [];
        for (const file of files) {
            if (accepted.length >= slots) {
                errors.push(`Maksimum ${limits.max_files} file dalam satu pesan.`);
                break;
            }
            const category = guessCategory(file.name, file.type);
            const isImage = category === "image";
            const maxMb = category === "video"
                ? limits.max_video_mb
                : (isImage ? limits.max_image_mb : limits.max_file_mb);
            if (file.size > maxMb * 1024 * 1024) {
                errors.push(`Ukuran "${file.name || "file"}" melebihi batas ${maxMb} MB.`);
                continue;
            }
            try {
                const item = await this.readFile(file, isImage);
                accepted.push(item);
            } catch (error) {
                errors.push(error.message || "Gagal membaca file.");
            }
        }
        if (accepted.length) {
            this.state.pendingAttachments = [...current, ...accepted];
        }
        this.state.error = errors.join(" ");
    }

    removeAttachment(index) {
        if (this.state.sending) {
            return;
        }
        this.state.pendingAttachments = this.state.pendingAttachments.filter(
            (item, idx) => idx !== index
        );
    }

    onDragOver(event) {
        if (!event.dataTransfer?.types?.includes("Files")) {
            return;
        }
        event.preventDefault();
        this.state.dragActive = true;
    }

    onDragLeave(event) {
        if (event.currentTarget?.contains(event.relatedTarget)) {
            return;
        }
        this.state.dragActive = false;
    }

    async onDrop(event) {
        event.preventDefault();
        this.state.dragActive = false;
        const files = Array.from(event.dataTransfer?.files || []);
        await this.addFiles(files);
        this.focusInput();
    }

    async onPaste(event) {
        const files = Array.from(event.clipboardData?.files || []);
        if (!files.length) {
            return;
        }
        event.preventDefault();
        await this.addFiles(files);
    }

    focusInput() {
        window.setTimeout(() => {
            this.textareaRef()?.focus();
        }, 0);
    }

    scrollToBottom() {
        window.setTimeout(() => {
            const el = this.scrollRef();
            if (el) {
                el.scrollTop = el.scrollHeight;
            }
        }, 0);
    }

    formatError(error) {
        return stripHtml(error?.message || error || "Terjadi kesalahan.").trim() || "Terjadi kesalahan.";
    }

    onKeydown(event) {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
            event.preventDefault();
            this.sendMessage();
        }
    }

    async sendMessage() {
        if (!this.canSend) {
            return;
        }
        const content = this.draft().trim();
        const pendingList = [...this.state.pendingAttachments];
        const attachments = pendingList.map((p) => ({
            name: p.name,
            mimetype: p.mimetype,
            data: p.data,
        }));
        const optimisticId = "temp-" + Date.now();
        const optimistic = {
            id: optimisticId,
            role: "user",
            content,
            status: "done",
            files: pendingList.map((p) => ({
                id: p.localId,
                name: p.name,
                mimetype: p.mimetype,
                size: p.size,
                category: p.category,
                direction: "upload",
                is_image: p.is_image,
                is_video: p.category === "video",
                is_audio: p.category === "audio",
                preview_url: p.preview || "",
                url: "",
            })),
        };
        const previousDraft = this.draft();
        this.draft.set("");
        this.state.pendingAttachments = [];
        this.state.error = "";
        this.state.sending = true;
        this.state.messages = [...this.state.messages, optimistic];
        this.scrollToBottom();
        try {
            const response = await rpc("/ai_chat_assistant/send", {
                session_id: this.state.activeSessionId,
                content,
                attachments,
            });
            this.state.messages = this.state.messages.filter((m) => m.id !== optimisticId);
            if (response?.session) {
                this.state.activeSessionId = response.session.id;
                this.updateSessionInList(response.session);
            }
            if (response?.user_message) {
                this.state.messages = [...this.state.messages, response.user_message];
            } else if (response?.validation_error) {
                this.draft.set(previousDraft);
                this.state.pendingAttachments = pendingList;
            }
            if (response?.assistant_message) {
                this.state.messages = [...this.state.messages, response.assistant_message];
            }
            if (response?.ok) {
                this.state.error = "";
            } else if (!response?.assistant_message) {
                this.state.error = response?.error || "Permintaan gagal.";
            }
        } catch (error) {
            this.state.messages = this.state.messages.filter((m) => m.id !== optimisticId);
            this.draft.set(previousDraft);
            this.state.pendingAttachments = pendingList;
            this.state.error = this.formatError(error);
        } finally {
            this.state.sending = false;
            this.scrollToBottom();
            this.focusInput();
        }
    }

    async copyMessage(message) {
        const text = message?.content || "";
        if (!text) {
            return;
        }
        try {
            if (navigator.clipboard && window.isSecureContext) {
                await navigator.clipboard.writeText(text);
            } else {
                const el = document.createElement("textarea");
                el.value = text;
                document.body.appendChild(el);
                el.select();
                document.execCommand("copy");
                el.remove();
            }
            this.state.copiedId = message.id;
            this.notification.add("Pesan disalin.", { type: "success" });
            window.setTimeout(() => {
                if (this.state.copiedId === message.id) {
                    this.state.copiedId = null;
                }
            }, 1800);
        } catch (error) {
            this.notification.add("Gagal menyalin pesan.", { type: "warning" });
        }
    }

    messageImages(message) {
        return (message?.files || []).filter((f) => f.is_image);
    }

    messageFiles(message) {
        return (message?.files || []).filter(
            (f) => !f.is_image || f.direction === "generated",
        );
    }

    fileIcon(file) {
        return fileIcon(file?.category);
    }

    formatBytes(value) {
        const size = Number(value) || 0;
        if (size < 1024) {
            return size + " B";
        }
        if (size < 1024 * 1024) {
            return (size / 1024).toFixed(1).replace(/\.0$/, "") + " KB";
        }
        return (size / (1024 * 1024)).toFixed(1).replace(/\.0$/, "") + " MB";
    }

    closeError() {
        this.state.error = "";
    }

    async openSettings() {
        try {
            await this.actionService.doAction({
                type: "ir.actions.act_window",
                name: "Settings",
                res_model: "res.config.settings",
                views: [
                    [false, "form"],
                    [false, "list"],
                ],
                target: "current",
            });
        } catch (error) {
            this.notification.add(this.formatError(error), { type: "danger" });
        }
    }

    toggleSidebar() {
        this.state.sidebarOpen = !this.state.sidebarOpen;
    }

    renderMarkdown(content) {
        return renderMarkdown(content);
    }

    formatNumber(value) {
        return new Intl.NumberFormat("en-US").format(Number(value) || 0);
    }
}

registry.category("actions").add("ai_chat_assistant.chat", AiChatAction);
