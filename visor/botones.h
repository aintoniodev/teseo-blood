/* Lo que la ventana de Linux enseña encima de las páginas: la barra de botones, el índice, los avisos y el título.
 * No decide nada del visor: manda órdenes (`EV_COMMAND`) y pinta el estado que Blood le cuenta (`host_tell`). Solo
 * pantalla completa, imprimir, copiar y abrir enlaces se hacen aquí, porque son del sistema. */

/* Los mismos números que `DO_*` y `TELL_*` en `app.blood`. */
enum {
    DO_OPEN = 1, DO_PREVIOUS, DO_NEXT, DO_PAGE, DO_ZOOM_IN, DO_ZOOM_OUT, DO_FIT_WIDTH, DO_FIT_PAGE, DO_NIGHT, DO_SEARCH,
    DO_FOUND_NEXT, DO_FOUND_PREVIOUS, DO_PLACE, DO_BACK
};
enum { TELL_STATE = 1, TELL_DOCUMENT, TELL_TITLE, TELL_OUTLINE, TELL_ERROR, TELL_COPY, TELL_URL, TELL_POINTER };
enum { STATUS_EMPTY, STATUS_LOADING, STATUS_FAILED, STATUS_READY };
enum { STATE_WORDS = 9, BAR_SECONDS = 3 };

/* En el orden en que lo manda `App.report`. */
static struct { uint64_t status, page, count, zoom, fit, night, search, going, back; } state;
_Static_assert(sizeof state == STATE_WORDS * 8, "el estado son nueve palabras");

static double cursor_x, cursor_y;
static char *document_path;
static GtkWidget *bar, *bar_box, *page_entry, *page_total, *zoom_label;
static GtkWidget *index_button, *back_button, *fit_button, *night_button, *search_button, *full_button, *print_button;
static GtkWidget *found_previous, *found_next;
static GtkWidget *index_panel, *index_title, *index_list, *index_scroll;
static GtkWidget *card, *card_title, *card_text;
static guint bar_timer;
static gboolean over_bar;

static void order(uint64_t what, double value) {
    push_event((TvEvent){.kind = EV_COMMAND, .key = what, .a = value}, NULL, NULL);
}

static gboolean writing_page(void) {
    GtkWidget *focus = gtk_window_get_focus(window);
    return focus && gtk_widget_is_ancestor(focus, page_entry);
}

static gboolean hide_bar(gpointer data) {
    (void)data;
    if (over_bar || writing_page()) return G_SOURCE_CONTINUE;
    gtk_revealer_set_reveal_child(GTK_REVEALER(bar), FALSE);
    bar_timer = 0;
    return G_SOURCE_REMOVE;
}
static void show_bar(void) {
    if (state.status != STATUS_READY) return;
    gtk_revealer_set_reveal_child(GTK_REVEALER(bar), TRUE);
    if (bar_timer) g_source_remove(bar_timer);
    bar_timer = g_timeout_add_seconds(BAR_SECONDS, hide_bar, NULL);
}
/* Al aparecer algo bajo un ratón quieto GTK repite el movimiento: solo cuenta si cambia de sitio. */
static void on_near(GtkEventControllerMotion *motion, double x, double y, gpointer data) {
    (void)motion, (void)data;
    static double last_x = -1, last_y = -1;
    if (fabs(x - last_x) < 1 && fabs(y - last_y) < 1) return;
    last_x = x;
    last_y = y;
    show_bar();
}
static void on_bar_enter(GtkEventControllerMotion *motion, double x, double y, gpointer data) {
    (void)motion, (void)x, (void)y, (void)data;
    over_bar = TRUE;
}
static void on_bar_leave(GtkEventControllerMotion *motion, gpointer data) {
    (void)motion, (void)data;
    over_bar = FALSE;
}

/* La entrada del índice en la que está la página actual. */
static void mark_index(gboolean scroll) {
    GtkListBoxRow *here = NULL;
    uint64_t best = 0;
    for (GtkWidget *row = gtk_widget_get_first_child(index_list); row; row = gtk_widget_get_next_sibling(row)) {
        uint64_t page = GPOINTER_TO_SIZE(g_object_get_data(G_OBJECT(row), "place")) >> 16;
        if (page != 0 && page <= state.page && page >= best) {
            best = page;
            here = GTK_LIST_BOX_ROW(row);
        }
    }
    gtk_list_box_select_row(GTK_LIST_BOX(index_list), here);
    graphene_point_t at;
    if (scroll && here && gtk_widget_compute_point(GTK_WIDGET(here), index_list, &GRAPHENE_POINT_INIT(0, 0), &at)) {
        GtkAdjustment *y = gtk_scrolled_window_get_vadjustment(GTK_SCROLLED_WINDOW(index_scroll));
        gtk_adjustment_set_value(y, at.y - gtk_adjustment_get_page_size(y) / 3);
    }
}
static gboolean mark_index_later(gpointer data) {
    (void)data;
    mark_index(TRUE);
    return G_SOURCE_REMOVE;
}
static void show_index(gboolean on) {
    on = on && gtk_widget_get_first_child(index_list) != NULL;
    if (on == gtk_widget_get_visible(index_panel)) return;
    gtk_widget_set_visible(index_panel, on);
    gtk_widget_grab_focus(view);
    /* Las filas no tienen sitio hasta que se colocan. */
    if (on) g_timeout_add(60, mark_index_later, NULL);
}
static void on_index_row(GtkListBox *list, GtkListBoxRow *row, gpointer data) {
    (void)list, (void)data;
    uint64_t place = GPOINTER_TO_SIZE(g_object_get_data(G_OBJECT(row), "place"));
    if (place) order(DO_PLACE, (double)place);
    gtk_widget_grab_focus(view);
}

/* Una línea por entrada: nivel, sitio y título. */
static void fill_index(char *lines) {
    gtk_list_box_remove_all(GTK_LIST_BOX(index_list));
    char *rest = lines, *line;
    while ((line = strsep(&rest, "\n"))) {
        char *title = line;
        char *level = strsep(&title, "\t"), *place = strsep(&title, "\t");
        if (!place || !title) continue;
        guint64 where = g_ascii_strtoull(place, NULL, 10);
        GtkWidget *box = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 8);
        gtk_widget_set_margin_start(box, 14 * (int)MIN(g_ascii_strtoull(level, NULL, 10), 8));
        GtkWidget *name = gtk_label_new(title);
        gtk_label_set_xalign(GTK_LABEL(name), 0);
        gtk_label_set_ellipsize(GTK_LABEL(name), PANGO_ELLIPSIZE_END);
        gtk_widget_set_hexpand(name, TRUE);
        gtk_box_append(GTK_BOX(box), name);
        GtkWidget *row = gtk_list_box_row_new();
        if (where) {
            char *number = g_strdup_printf("%" G_GUINT64_FORMAT, where >> 16);
            GtkWidget *page = gtk_label_new(number);
            gtk_widget_add_css_class(page, "dim-label");
            gtk_box_append(GTK_BOX(box), page);
            g_free(number);
        }
        gtk_widget_set_tooltip_text(row, title);
        gtk_widget_set_sensitive(row, where != 0);
        gtk_widget_set_focusable(row, FALSE);
        g_object_set_data(G_OBJECT(row), "place", GSIZE_TO_POINTER(where));
        gtk_list_box_row_set_child(GTK_LIST_BOX_ROW(row), box);
        gtk_list_box_append(GTK_LIST_BOX(index_list), row);
    }
    gtk_widget_set_sensitive(index_button, gtk_widget_get_first_child(index_list) != NULL);
    mark_index(FALSE);
}

static void set_title(const char *title) {
    char *whole = title ? g_strdup_printf("%s — Teseo", title) : g_strdup("Teseo");
    gtk_window_set_title(window, whole);
    gtk_label_set_text(GTK_LABEL(index_title), title ? title : "");
    g_free(whole);
}

static void set_document(const char *path) {
    g_free(document_path);
    document_path = path ? g_strdup(path) : NULL;
    char *name = path ? g_filename_display_basename(path) : NULL;
    if (name && g_str_has_suffix(name, ".pdf")) name[strlen(name) - 4] = 0;
    set_title(name);
    g_free(name);
    fill_index((char[]){""});
    show_index(FALSE);
    gtk_widget_set_sensitive(print_button, path != NULL);
}

static void tell_user(const char *what, const char *why) {
    GtkAlertDialog *dialog = gtk_alert_dialog_new("%s", what);
    if (why) gtk_alert_dialog_set_detail(dialog, why);
    gtk_alert_dialog_show(dialog, window);
    g_object_unref(dialog);
}

static void on_printed(GObject *dialog, GAsyncResult *result, gpointer data) {
    (void)data;
    GError *error = NULL;
    if (!gtk_print_dialog_print_file_finish(GTK_PRINT_DIALOG(dialog), result, &error) &&
        !g_error_matches(error, GTK_DIALOG_ERROR, GTK_DIALOG_ERROR_DISMISSED) &&
        !g_error_matches(error, GTK_DIALOG_ERROR, GTK_DIALOG_ERROR_CANCELLED))
        tell_user("No se ha podido imprimir", error ? error->message : NULL);
    g_clear_error(&error);
}
/* Va el archivo tal cual: la impresora recibe el PDF, no una imagen de la pantalla. */
static void print_document(void) {
    if (!document_path) return;
    GtkPrintDialog *dialog = gtk_print_dialog_new();
    GFile *file = g_file_new_for_path(document_path);
    gtk_print_dialog_set_title(dialog, "Imprimir");
    gtk_print_dialog_print_file(dialog, window, NULL, file, NULL, on_printed, NULL);
    g_object_unref(file);
    g_object_unref(dialog);
}

static void on_launched(GObject *launcher, GAsyncResult *result, gpointer data) {
    (void)data;
    GError *error = NULL;
    if (!gtk_uri_launcher_launch_finish(GTK_URI_LAUNCHER(launcher), result, &error) &&
        !g_error_matches(error, GTK_DIALOG_ERROR, GTK_DIALOG_ERROR_DISMISSED))
        tell_user("No se ha podido abrir el enlace", error ? error->message : NULL);
    g_clear_error(&error);
}

static void toggle_full(void) {
    if (gtk_window_is_fullscreen(window)) gtk_window_unfullscreen(window);
    else gtk_window_fullscreen(window);
}
static void on_full(GObject *object, GParamSpec *spec, gpointer data) {
    (void)object, (void)spec, (void)data;
    gboolean full = gtk_window_is_fullscreen(window);
    gtk_button_set_icon_name(GTK_BUTTON(full_button), full ? "view-restore-symbolic" : "view-fullscreen-symbolic");
}

/* Escape cierra lo último que se abrió. Buscar y elegir página los cierra Blood, que también recibe la tecla. */
static void ui_escape(void) {
    if (state.search || state.going) return;
    if (gtk_widget_get_visible(index_panel)) show_index(FALSE);
    else if (gtk_window_is_fullscreen(window)) gtk_window_unfullscreen(window);
}

/* Las teclas de la ventana, estén donde esté el foco. */
static gboolean on_shortcut(GtkEventControllerKey *keys, guint keyval, guint code, GdkModifierType mods, gpointer data) {
    (void)keys, (void)code, (void)data;
    if (keyval == GDK_KEY_F11) toggle_full();
    else if (keyval == GDK_KEY_F9) show_index(!gtk_widget_get_visible(index_panel));
    else if ((keyval == GDK_KEY_p || keyval == GDK_KEY_P) && mods & GDK_CONTROL_MASK) print_document();
    else return FALSE;
    return TRUE;
}

static void set_on(GtkWidget *button, gboolean on) {
    if (on) gtk_widget_add_css_class(button, "on");
    else gtk_widget_remove_css_class(button, "on");
}

static void show_state(void) {
    char text[32];
    gboolean ready = state.status == STATUS_READY;
    if (!writing_page()) {
        g_snprintf(text, sizeof text, "%" G_GUINT64_FORMAT, (guint64)state.page);
        gtk_editable_set_text(GTK_EDITABLE(page_entry), text);
    }
    g_snprintf(text, sizeof text, "de %" G_GUINT64_FORMAT, (guint64)state.count);
    gtk_label_set_text(GTK_LABEL(page_total), text);
    g_snprintf(text, sizeof text, "%" G_GUINT64_FORMAT " %%", (guint64)state.zoom);
    gtk_label_set_text(GTK_LABEL(zoom_label), text);
    gtk_widget_set_visible(back_button, state.back != 0);
    gtk_widget_set_visible(found_previous, state.search != 0);
    gtk_widget_set_visible(found_next, state.search != 0);
    set_on(search_button, state.search != 0);
    set_on(night_button, state.night != 0);
    set_on(fit_button, state.fit == 2);
    gtk_widget_set_tooltip_text(fit_button, state.fit == 2 ? "Ajustar al ancho (Ctrl+0)" : "Ver la página entera (Ctrl+9)");
    gtk_widget_set_visible(card, state.status == STATUS_EMPTY || state.status == STATUS_FAILED);
    if (state.status == STATUS_EMPTY) {
        gtk_label_set_text(GTK_LABEL(card_title), "Abre un PDF");
        gtk_label_set_text(GTK_LABEL(card_text), "Pulsa el botón o arrastra aquí el archivo.");
    }
    if (!ready) gtk_revealer_set_reveal_child(GTK_REVEALER(bar), FALSE);
    if (gtk_widget_get_visible(index_panel)) mark_index(FALSE);
}

typedef struct { uint64_t kind, word; char *bytes; } Told;

static gboolean on_told(gpointer data) {
    Told *told = data;
    static const char *const shapes[] = {"default", "text", "pointer"};
    switch (told->kind) {
    case TELL_STATE: {
        uint64_t before = state.status, back = state.back;
        memcpy(&state, told->bytes, sizeof state);
        show_state();
        /* Que se vea al abrir, y al poder volver de un enlace. */
        if (state.status == STATUS_READY && (before != STATUS_READY || state.back > back)) show_bar();
        break;
    }
    case TELL_DOCUMENT: set_document(told->bytes); break;
    case TELL_TITLE:
        /* Los que pone sola la aplicación que hizo el PDF dicen menos que el nombre del archivo. */
        if (!g_str_has_prefix(told->bytes, "Microsoft Word") && g_ascii_strcasecmp(told->bytes, "untitled") != 0)
            set_title(told->bytes);
        break;
    case TELL_OUTLINE: fill_index(told->bytes); break;
    case TELL_ERROR:
        set_document(NULL);
        gtk_label_set_text(GTK_LABEL(card_title), "No se puede abrir este PDF");
        gtk_label_set_text(GTK_LABEL(card_text), told->bytes);
        break;
    case TELL_COPY: gdk_clipboard_set_text(gtk_widget_get_clipboard(view), told->bytes); break;
    case TELL_URL: {
        GtkUriLauncher *launcher = gtk_uri_launcher_new(told->bytes);
        gtk_uri_launcher_launch(launcher, window, NULL, on_launched, NULL);
        g_object_unref(launcher);
        break;
    }
    case TELL_POINTER: gtk_widget_set_cursor_from_name(view, shapes[told->word < 3 ? told->word : 0]); break;
    }
    g_free(told->bytes);
    g_free(told);
    return G_SOURCE_REMOVE;
}
/* Llega en el hilo del visor: se copia y se atiende en el de GTK, en orden. */
static uint64_t host_tell(uint64_t kind, uint64_t at, uint64_t len) {
    Told *told = g_new0(Told, 1);
    told->kind = kind;
    if (kind == TELL_POINTER) told->word = at;
    else if (kind == TELL_STATE) {
        told->bytes = g_malloc0(sizeof state);
        memcpy(told->bytes, (const void *)(uintptr_t)at, MIN(len, STATE_WORDS) * 8);
    } else told->bytes = g_utf8_make_valid(len ? (const char *)(uintptr_t)at : "", (gssize)len);
    g_idle_add_full(G_PRIORITY_DEFAULT, on_told, told, NULL);
    return 0;
}

static void on_order(GtkButton *button, gpointer what) {
    (void)button;
    order(GPOINTER_TO_SIZE(what), 0);
}
static void on_index_button(GtkButton *button, gpointer data) {
    (void)button, (void)data;
    show_index(!gtk_widget_get_visible(index_panel));
}
static void on_fit(GtkButton *button, gpointer data) {
    (void)button, (void)data;
    order(state.fit == 2 ? DO_FIT_WIDTH : DO_FIT_PAGE, 0);
}
static void on_page(GtkEntry *entry, gpointer data) {
    (void)data;
    guint64 page = g_ascii_strtoull(gtk_editable_get_text(GTK_EDITABLE(entry)), NULL, 10);
    if (page) order(DO_PAGE, (double)page);
    gtk_widget_grab_focus(view);
    show_state();
}
static gboolean on_page_key(GtkEventControllerKey *keys, guint keyval, guint code, GdkModifierType mods, gpointer data) {
    (void)keys, (void)code, (void)mods, (void)data;
    if (keyval != GDK_KEY_Escape) return FALSE;
    gtk_widget_grab_focus(view);
    show_state();
    return TRUE;
}

/* Los botones no se llevan el foco: las teclas siguen siendo del visor. */
static GtkWidget *add_button(const char *icon, const char *tip, GCallback clicked, gsize what) {
    GtkWidget *button = gtk_button_new_from_icon_name(icon);
    gtk_widget_set_tooltip_text(button, tip);
    gtk_accessible_update_property(GTK_ACCESSIBLE(button), GTK_ACCESSIBLE_PROPERTY_LABEL, tip, -1);
    gtk_widget_set_focusable(button, FALSE);
    gtk_widget_add_css_class(button, "flat");
    g_signal_connect(button, "clicked", clicked, GSIZE_TO_POINTER(what));
    gtk_box_append(GTK_BOX(bar_box), button);
    return button;
}
static void add_line(void) {
    gtk_box_append(GTK_BOX(bar_box), gtk_separator_new(GTK_ORIENTATION_VERTICAL));
}

static const char ui_css[] =
    ".teseo-bar { background: rgba(38,38,42,.96); color: #f2f2f2; border-radius: 12px; padding: 5px;"
    "  margin: 0 8px 14px 8px; box-shadow: 0 2px 10px rgba(0,0,0,.45); }"
    ".teseo-bar button { min-width: 32px; min-height: 32px; padding: 0; border-radius: 8px; color: #f2f2f2; }"
    ".teseo-bar button:hover { background: rgba(255,255,255,.14); }"
    ".teseo-bar button:disabled { opacity: .35; }"
    ".teseo-bar button.on { background: #3584e4; }"
    ".teseo-bar separator { margin: 6px 5px; background: rgba(255,255,255,.18); }"
    ".teseo-bar entry { min-height: 28px; background: rgba(255,255,255,.12); color: #f2f2f2; }"
    ".teseo-index { background: #26262a; color: #f2f2f2; }"
    ".teseo-index list { background: transparent; }"
    ".teseo-index row { padding: 7px 10px; border-radius: 6px; margin: 0 6px; }"
    ".teseo-index .book { font-weight: bold; padding: 12px 14px; }"
    ".teseo-card { color: #f2f2f2; padding: 24px; }"
    ".teseo-card .big { font-size: 20px; font-weight: bold; }";

static GtkWidget *ui_build(void) {
#if GTK_CHECK_VERSION(4, 20, 0)
    g_object_set(gtk_settings_get_default(), "gtk-interface-color-scheme", GTK_INTERFACE_COLOR_SCHEME_DARK, NULL);
#else
    g_object_set(gtk_settings_get_default(), "gtk-application-prefer-dark-theme", TRUE, NULL);
#endif
    GtkCssProvider *css = gtk_css_provider_new();
    gtk_css_provider_load_from_string(css, ui_css);
    gtk_style_context_add_provider_for_display(gdk_display_get_default(), GTK_STYLE_PROVIDER(css),
                                               GTK_STYLE_PROVIDER_PRIORITY_APPLICATION);
    g_object_unref(css);

    bar_box = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 2);
    gtk_widget_add_css_class(bar_box, "teseo-bar");
    index_button = add_button("view-list-symbolic", "Índice (F9)", G_CALLBACK(on_index_button), 0);
    back_button = add_button("edit-undo-symbolic", "Volver adonde estabas (Alt+Izquierda)", G_CALLBACK(on_order), DO_BACK);
    add_line();
    add_button("go-up-symbolic", "Página anterior", G_CALLBACK(on_order), DO_PREVIOUS);
    page_entry = gtk_entry_new();
    gtk_editable_set_width_chars(GTK_EDITABLE(page_entry), 4);
    gtk_editable_set_max_width_chars(GTK_EDITABLE(page_entry), 4);
    gtk_editable_set_alignment(GTK_EDITABLE(page_entry), 1);
    gtk_entry_set_input_purpose(GTK_ENTRY(page_entry), GTK_INPUT_PURPOSE_DIGITS);
    gtk_widget_set_tooltip_text(page_entry, "Ir a la página (Ctrl+G)");
    gtk_widget_set_valign(page_entry, GTK_ALIGN_CENTER);
    g_signal_connect(page_entry, "activate", G_CALLBACK(on_page), NULL);
    GtkEventController *page_keys = gtk_event_controller_key_new();
    gtk_event_controller_set_propagation_phase(page_keys, GTK_PHASE_CAPTURE);
    g_signal_connect(page_keys, "key-pressed", G_CALLBACK(on_page_key), NULL);
    gtk_widget_add_controller(page_entry, page_keys);
    gtk_box_append(GTK_BOX(bar_box), page_entry);
    page_total = gtk_label_new("");
    gtk_widget_set_margin_start(page_total, 4);
    gtk_box_append(GTK_BOX(bar_box), page_total);
    add_button("go-down-symbolic", "Página siguiente", G_CALLBACK(on_order), DO_NEXT);
    add_line();
    add_button("zoom-out-symbolic", "Más pequeño (Ctrl+−)", G_CALLBACK(on_order), DO_ZOOM_OUT);
    zoom_label = gtk_label_new("");
    gtk_label_set_width_chars(GTK_LABEL(zoom_label), 5);
    gtk_box_append(GTK_BOX(bar_box), zoom_label);
    add_button("zoom-in-symbolic", "Más grande (Ctrl++)", G_CALLBACK(on_order), DO_ZOOM_IN);
    fit_button = add_button("zoom-fit-best-symbolic", "", G_CALLBACK(on_fit), 0);
    add_line();
    search_button = add_button("edit-find-symbolic", "Buscar (Ctrl+F)", G_CALLBACK(on_order), DO_SEARCH);
    found_previous = add_button("go-previous-symbolic", "Resultado anterior (Mayús+Intro)", G_CALLBACK(on_order), DO_FOUND_PREVIOUS);
    found_next = add_button("go-next-symbolic", "Resultado siguiente (Intro)", G_CALLBACK(on_order), DO_FOUND_NEXT);
    night_button = add_button("weather-clear-night-symbolic", "Modo noche (Ctrl+N)", G_CALLBACK(on_order), DO_NIGHT);
    full_button = add_button("view-fullscreen-symbolic", "Pantalla completa (F11)", G_CALLBACK(toggle_full), 0);
    add_line();
    print_button = add_button("document-print-symbolic", "Imprimir (Ctrl+P)", G_CALLBACK(print_document), 0);
    add_button("document-open-symbolic", "Abrir otro PDF (Ctrl+O)", G_CALLBACK(on_order), DO_OPEN);

    bar = gtk_revealer_new();
    gtk_revealer_set_transition_type(GTK_REVEALER(bar), GTK_REVEALER_TRANSITION_TYPE_CROSSFADE);
    gtk_revealer_set_child(GTK_REVEALER(bar), bar_box);
    gtk_widget_set_halign(bar, GTK_ALIGN_CENTER);
    gtk_widget_set_valign(bar, GTK_ALIGN_END);
    GtkEventController *inside = gtk_event_controller_motion_new();
    g_signal_connect(inside, "enter", G_CALLBACK(on_bar_enter), NULL);
    g_signal_connect(inside, "leave", G_CALLBACK(on_bar_leave), NULL);
    gtk_widget_add_controller(bar, inside);

    card = gtk_box_new(GTK_ORIENTATION_VERTICAL, 14);
    gtk_widget_add_css_class(card, "teseo-card");
    gtk_widget_set_halign(card, GTK_ALIGN_CENTER);
    gtk_widget_set_valign(card, GTK_ALIGN_CENTER);
    card_title = gtk_label_new("");
    gtk_widget_add_css_class(card_title, "big");
    card_text = gtk_label_new("");
    gtk_label_set_wrap(GTK_LABEL(card_text), TRUE);
    gtk_label_set_max_width_chars(GTK_LABEL(card_text), 48);
    gtk_label_set_justify(GTK_LABEL(card_text), GTK_JUSTIFY_CENTER);
    GtkWidget *open = gtk_button_new_with_label("Abrir un PDF…");
    gtk_widget_add_css_class(open, "suggested-action");
    gtk_widget_set_halign(open, GTK_ALIGN_CENTER);
    gtk_widget_set_focusable(open, FALSE);
    g_signal_connect(open, "clicked", G_CALLBACK(on_order), GSIZE_TO_POINTER(DO_OPEN));
    gtk_box_append(GTK_BOX(card), card_title);
    gtk_box_append(GTK_BOX(card), card_text);
    gtk_box_append(GTK_BOX(card), open);
    gtk_widget_set_visible(card, FALSE);

    GtkWidget *pages = gtk_overlay_new();
    gtk_widget_set_hexpand(pages, TRUE);
    gtk_overlay_set_child(GTK_OVERLAY(pages), view);
    gtk_overlay_add_overlay(GTK_OVERLAY(pages), card);
    gtk_overlay_add_overlay(GTK_OVERLAY(pages), bar);
    GtkEventController *near = gtk_event_controller_motion_new();
    gtk_event_controller_set_propagation_phase(near, GTK_PHASE_CAPTURE);
    g_signal_connect(near, "motion", G_CALLBACK(on_near), NULL);
    gtk_widget_add_controller(pages, near);

    index_title = gtk_label_new("");
    gtk_widget_add_css_class(index_title, "book");
    gtk_label_set_xalign(GTK_LABEL(index_title), 0);
    gtk_label_set_ellipsize(GTK_LABEL(index_title), PANGO_ELLIPSIZE_END);
    index_list = gtk_list_box_new();
    g_signal_connect(index_list, "row-activated", G_CALLBACK(on_index_row), NULL);
    index_scroll = gtk_scrolled_window_new();
    gtk_scrolled_window_set_policy(GTK_SCROLLED_WINDOW(index_scroll), GTK_POLICY_NEVER, GTK_POLICY_AUTOMATIC);
    gtk_scrolled_window_set_child(GTK_SCROLLED_WINDOW(index_scroll), index_list);
    gtk_widget_set_vexpand(index_scroll, TRUE);
    index_panel = gtk_box_new(GTK_ORIENTATION_VERTICAL, 0);
    gtk_widget_add_css_class(index_panel, "teseo-index");
    gtk_widget_set_size_request(index_panel, 280, -1);
    gtk_box_append(GTK_BOX(index_panel), index_title);
    gtk_box_append(GTK_BOX(index_panel), index_scroll);
    gtk_widget_set_visible(index_panel, FALSE);

    GtkWidget *all = gtk_box_new(GTK_ORIENTATION_HORIZONTAL, 0);
    gtk_box_append(GTK_BOX(all), index_panel);
    gtk_box_append(GTK_BOX(all), pages);

    GtkEventController *shortcuts = gtk_event_controller_key_new();
    gtk_event_controller_set_propagation_phase(shortcuts, GTK_PHASE_CAPTURE);
    g_signal_connect(shortcuts, "key-pressed", G_CALLBACK(on_shortcut), NULL);
    gtk_widget_add_controller(GTK_WIDGET(window), shortcuts);
    g_signal_connect(window, "notify::fullscreened", G_CALLBACK(on_full), NULL);
    set_document(NULL);
    return all;
}
