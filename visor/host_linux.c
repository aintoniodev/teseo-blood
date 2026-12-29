/* La ventana de `teseo-visor` en Linux, con GTK 4. Hace lo mismo que `host.m` en macOS, y solo traduce: abrir la
 * ventana, pasar teclas, rueda, pellizco, ratón, tamaño, escala y archivos soltados, enseñar el diálogo de abrir y
 * copiar los píxeles. Qué hace cada cosa lo decide Blood (`app.blood`). La barra de botones, el índice y los avisos
 * están en `botones.h`.
 *
 * GTK manda en el hilo principal y pone cada evento en una cola; el visor corre su bucle en otro hilo. */
#include <glib-unix.h>
#include <gtk/gtk.h>
#include <math.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "paginas.h"

uint64_t teseo_visor_run(uint64_t argc, uint64_t argv, uint64_t host);

/* Los mismos números que `key_of` y `App.take`. */
enum { EV_RESIZE = 1, EV_KEY, EV_MODIFIERS, EV_WHEEL, EV_CURSOR, EV_PINCH, EV_DROP, EV_CLOSE, EV_REDRAW, EV_WAKE, EV_COMMAND, EV_BUTTON };
enum {
    KEY_ESCAPE = 1, KEY_ENTER, KEY_BACKSPACE, KEY_DOWN, KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_PAGE_DOWN, KEY_PAGE_UP,
    KEY_SPACE, KEY_HOME, KEY_END, KEY_CHARACTER, KEY_OTHER
};

/* `RawEvent`: diez palabras de 64 bits. */
typedef struct {
    uint64_t kind, key, modifiers;
    double a, b, c;
    const char *text;
    uint64_t text_len;
    const char *character;
    uint64_t character_len;
} TvEvent;
_Static_assert(sizeof(TvEvent) == 80, "RawEvent son diez palabras");

typedef struct Node {
    TvEvent event;
    struct Node *next;
} Node;

static GMutex queue_lock;
static GCond queue_signal;
static Node *queue_head, *queue_tail;
static int wake_pending;
/* El texto del último evento entregado, que vive hasta pedir el siguiente. */
static char *held_text, *held_character;

static void push_event(TvEvent e, const char *text, const char *character) {
    Node *node = g_new0(Node, 1);
    e.text = g_strdup(text);
    e.text_len = text ? strlen(text) : 0;
    e.character = g_strdup(character);
    e.character_len = character ? strlen(character) : 0;
    node->event = e;
    g_mutex_lock(&queue_lock);
    if (queue_tail) queue_tail->next = node;
    else queue_head = node;
    queue_tail = node;
    g_cond_signal(&queue_signal);
    g_mutex_unlock(&queue_lock);
}

static void push_plain(uint64_t kind, double a, double b, double c) {
    push_event((TvEvent){.kind = kind, .a = a, .b = b, .c = c}, NULL, NULL);
}

/* Lo llaman los hilos de Blood (`Wake`): basta un aviso pendiente. */
static uint64_t host_wake(uint64_t ctx, uint64_t unused_a, uint64_t unused_b) {
    (void)ctx, (void)unused_a, (void)unused_b;
    g_mutex_lock(&queue_lock);
    int already = wake_pending;
    wake_pending = 1;
    g_mutex_unlock(&queue_lock);
    if (!already) push_plain(EV_WAKE, 0, 0, 0);
    return 0;
}

static uint64_t host_next_event(uint64_t out, uint64_t wait, uint64_t unused) {
    (void)unused;
    g_clear_pointer(&held_text, g_free);
    g_clear_pointer(&held_character, g_free);
    g_mutex_lock(&queue_lock);
    while (!queue_head && wait) g_cond_wait(&queue_signal, &queue_lock);
    Node *node = queue_head;
    if (node) {
        queue_head = node->next;
        if (!queue_head) queue_tail = NULL;
        if (node->event.kind == EV_WAKE) wake_pending = 0;
    }
    g_mutex_unlock(&queue_lock);
    if (!node) return 0;
    held_text = (char *)node->event.text;
    held_character = (char *)node->event.character;
    memcpy((void *)(uintptr_t)out, &node->event, sizeof(TvEvent));
    g_free(node);
    return 1;
}

static GtkWindow *window;
static GtkWidget *view;
static void ask_close(void);
static GtkIMContext *input;
static GdkTexture *shown;

static double view_scale(void) {
    GdkSurface *surface = gtk_native_get_surface(GTK_NATIVE(window));
    return surface ? gdk_surface_get_scale(surface) : 1.0;
}

static void report_size(void) {
    int w = gtk_widget_get_width(view), h = gtk_widget_get_height(view);
    double scale = view_scale();
    if (w > 0 && h > 0) push_plain(EV_RESIZE, round(w * scale), round(h * scale), scale);
}

typedef struct { GtkWidget parent; } TvView;
typedef struct { GtkWidgetClass parent; } TvViewClass;
G_DEFINE_TYPE(TvView, tv_view, GTK_TYPE_WIDGET)

static void tv_view_size_allocate(GtkWidget *widget, int width, int height, int baseline) {
    (void)widget, (void)width, (void)height, (void)baseline;
    report_size();
}
static void tv_view_snapshot(GtkWidget *widget, GtkSnapshot *snapshot) {
    (void)widget;
    if (!shown) return;
    double scale = view_scale();
    graphene_rect_t box = GRAPHENE_RECT_INIT(0, 0, gdk_texture_get_width(shown) / scale,
                                             gdk_texture_get_height(shown) / scale);
    gtk_snapshot_append_scaled_texture(snapshot, shown, GSK_SCALING_FILTER_NEAREST, &box);
}
static void tv_view_class_init(TvViewClass *class) {
    GTK_WIDGET_CLASS(class)->size_allocate = tv_view_size_allocate;
    GTK_WIDGET_CLASS(class)->snapshot = tv_view_snapshot;
}
static void tv_view_init(TvView *self) {
    gtk_widget_set_focusable(GTK_WIDGET(self), TRUE);
    gtk_widget_set_overflow(GTK_WIDGET(self), GTK_OVERFLOW_HIDDEN);
}

static uint64_t modifiers_of(GdkModifierType state) {
    uint64_t m = 0;
    if (state & GDK_SHIFT_MASK) m |= 1;
    if (state & GDK_CONTROL_MASK) m |= 2;
    if (state & GDK_ALT_MASK) m |= 4;
    if (state & GDK_SUPER_MASK) m |= 8;
    return m;
}

#include "botones.h"

static gboolean on_key(GtkEventControllerKey *keys, guint keyval, guint code, GdkModifierType state, gpointer data) {
    (void)keys, (void)code, (void)data;
    TvEvent e = {.kind = EV_KEY, .modifiers = modifiers_of(state)};
    char character[8] = "";
    gunichar c = gdk_keyval_to_unicode(keyval);
    if (c >= 0x20 && c != 0x7F) character[g_unichar_to_utf8(c, character)] = 0;
    switch (keyval) {
    case GDK_KEY_Escape:
        e.key = KEY_ESCAPE;
        ui_escape();
        break;
    case GDK_KEY_Return: case GDK_KEY_KP_Enter: e.key = KEY_ENTER; break;
    case GDK_KEY_BackSpace: e.key = KEY_BACKSPACE; break;
    case GDK_KEY_Down: case GDK_KEY_KP_Down: e.key = KEY_DOWN; break;
    case GDK_KEY_Up: case GDK_KEY_KP_Up: e.key = KEY_UP; break;
    case GDK_KEY_Left: case GDK_KEY_KP_Left: e.key = KEY_LEFT; break;
    case GDK_KEY_Right: case GDK_KEY_KP_Right: e.key = KEY_RIGHT; break;
    case GDK_KEY_Page_Down: case GDK_KEY_KP_Page_Down: e.key = KEY_PAGE_DOWN; break;
    case GDK_KEY_Page_Up: case GDK_KEY_KP_Page_Up: e.key = KEY_PAGE_UP; break;
    case GDK_KEY_space: e.key = KEY_SPACE; break;
    case GDK_KEY_Home: case GDK_KEY_KP_Home: e.key = KEY_HOME; break;
    case GDK_KEY_End: case GDK_KEY_KP_End: e.key = KEY_END; break;
    default: e.key = character[0] ? KEY_CHARACTER : KEY_OTHER; break;
    }
    push_event(e, state & (GDK_CONTROL_MASK | GDK_ALT_MASK | GDK_SUPER_MASK) ? NULL : character, character);
    return TRUE;
}
/* Lo que escribe el método de entrada: así valen los acentos de tecla muerta. */
static void on_commit(GtkIMContext *context, const char *text, gpointer keys) {
    (void)context;
    TvEvent e = {.kind = EV_KEY, .key = strcmp(text, " ") == 0 ? KEY_SPACE : KEY_CHARACTER};
    e.modifiers = modifiers_of(gtk_event_controller_get_current_event_state(keys));
    push_event(e, text, text);
}
static gboolean on_modifiers(GtkEventControllerKey *keys, GdkModifierType state, gpointer data) {
    (void)keys, (void)data;
    push_event((TvEvent){.kind = EV_MODIFIERS, .modifiers = modifiers_of(state)}, NULL, NULL);
    return FALSE;
}
static void on_focus(GObject *object, GParamSpec *spec, gpointer data) {
    (void)spec, (void)data;
    if (gtk_window_is_active(GTK_WINDOW(object))) gtk_im_context_focus_in(input);
    else {
        gtk_im_context_focus_out(input);
        push_plain(EV_MODIFIERS, 0, 0, 0);
    }
}

/* En GTK bajar es positivo; en `app.blood`, como en AppKit, es negativo. */
static gboolean on_scroll(GtkEventControllerScroll *wheel, double dx, double dy, gpointer data) {
    (void)data;
    TvEvent e = {.kind = EV_WHEEL, .a = -dx, .b = -dy};
    e.modifiers = modifiers_of(gtk_event_controller_get_current_event_state(GTK_EVENT_CONTROLLER(wheel)));
    e.key = gtk_event_controller_scroll_get_unit(wheel) == GDK_SCROLL_UNIT_WHEEL;
    push_event(e, NULL, NULL);
    return TRUE;
}
static void on_motion(GtkEventControllerMotion *motion, double x, double y, gpointer data) {
    (void)motion, (void)data;
    cursor_x = x;
    cursor_y = y;
    push_plain(EV_CURSOR, x, y, 0);
}

/* Los botones, sin gesto de GTK: el de clic se anula al arrastrar y aquí arrastrar es seleccionar. La posición es la
 * del último movimiento. */
static gboolean on_button(GtkEventControllerLegacy *mouse, GdkEvent *event, gpointer data) {
    (void)mouse, (void)data;
    static guint32 last_time;
    static double last_x, last_y;
    static int clicks;
    GdkEventType type = gdk_event_get_event_type(event);
    if (type != GDK_BUTTON_PRESS && type != GDK_BUTTON_RELEASE) return FALSE;
    if (gdk_button_event_get_button(event) != GDK_BUTTON_PRIMARY) return FALSE;
    TvEvent e = {.kind = EV_BUTTON, .a = cursor_x, .b = cursor_y};
    e.modifiers = modifiers_of(gdk_event_get_modifier_state(event));
    if (type == GDK_BUTTON_PRESS) {
        int pause = 400;
        g_object_get(gtk_widget_get_settings(view), "gtk-double-click-time", &pause, NULL);
        guint32 now = gdk_event_get_time(event);
        gboolean again = now - last_time < (guint32)pause && fabs(cursor_x - last_x) < 5 && fabs(cursor_y - last_y) < 5;
        clicks = again ? clicks % 3 + 1 : 1;
        last_time = now;
        last_x = cursor_x;
        last_y = cursor_y;
        e.key = (uint64_t)clicks;
        gtk_widget_grab_focus(view);
    }
    push_event(e, NULL, NULL);
    return FALSE;
}
static double pinch_last;
static void on_pinch_begin(GtkGesture *gesture, GdkEventSequence *sequence, gpointer data) {
    (void)gesture, (void)sequence, (void)data;
    pinch_last = 1.0;
}
static void on_pinch(GtkGestureZoom *gesture, double scale, gpointer data) {
    (void)gesture, (void)data;
    if (scale <= 0) return;
    push_plain(EV_PINCH, scale / pinch_last - 1.0, 0, 0);
    pinch_last = scale;
}
static gboolean on_drop(GtkDropTarget *target, const GValue *value, double x, double y, gpointer data) {
    (void)target, (void)x, (void)y, (void)data;
    GSList *files = g_value_get_boxed(value);
    for (GSList *at = files; at; at = at->next) {
        char *path = g_file_get_path(at->data);
        if (path) push_event((TvEvent){.kind = EV_DROP}, path, NULL);
        g_free(path);
    }
    return files != NULL;
}
static GMutex pick_lock;
static GCond pick_signal;
static int pick_done;
static char *pick_path;

/* Con el diálogo de abrir en pantalla el visor espera en `host_pick_file`: se le suelta para que pueda salir. */
static void ask_close(void) {
    push_plain(EV_CLOSE, 0, 0, 0);
    g_mutex_lock(&pick_lock);
    pick_done = 1;
    g_cond_signal(&pick_signal);
    g_mutex_unlock(&pick_lock);
}
static gboolean on_close(GtkWindow *w, gpointer data) {
    (void)w, (void)data;
    ask_close();
    return TRUE;
}

/* Al cerrar la sesión: se sale por el mismo camino, que guarda la página. */
static gboolean on_signal(gpointer data) {
    (void)data;
    ask_close();
    return G_SOURCE_CONTINUE;
}

/* Los píxeles `0x00RRGGBB` pasan a una textura que la vista pinta en el hilo principal. Si llegan varios fotogramas
 * antes de pintar, vale el último. */
static GMutex frame_lock;
static GdkTexture *frame_next;

static gboolean show_frame(gpointer data) {
    (void)data;
    g_mutex_lock(&frame_lock);
    GdkTexture *next = g_steal_pointer(&frame_next);
    g_mutex_unlock(&frame_lock);
    if (next) {
        g_clear_object(&shown);
        shown = next;
        gtk_widget_queue_draw(view);
    }
    return G_SOURCE_REMOVE;
}
static uint64_t host_present(uint64_t pixels, uint64_t width, uint64_t height) {
    size_t size = (size_t)width * (size_t)height * 4;
    if (size == 0) return 0;
    GBytes *bytes = g_bytes_new((const void *)(uintptr_t)pixels, size);
    GdkTexture *texture = gdk_memory_texture_new((int)width, (int)height, GDK_MEMORY_B8G8R8X8, bytes, width * 4);
    g_bytes_unref(bytes);
    g_mutex_lock(&frame_lock);
    gboolean waiting = frame_next != NULL;
    g_clear_object(&frame_next);
    frame_next = texture;
    g_mutex_unlock(&frame_lock);
    if (!waiting) g_idle_add_full(G_PRIORITY_DEFAULT, show_frame, NULL, NULL);
    return 0;
}

static void on_picked(GObject *dialog, GAsyncResult *result, gpointer data) {
    (void)data;
    GFile *file = gtk_file_dialog_open_finish(GTK_FILE_DIALOG(dialog), result, NULL);
    g_mutex_lock(&pick_lock);
    pick_path = file ? g_file_get_path(file) : NULL;
    pick_done = 1;
    g_cond_signal(&pick_signal);
    g_mutex_unlock(&pick_lock);
    g_clear_object(&file);
}
static gboolean show_dialog(gpointer data) {
    (void)data;
    GtkFileDialog *dialog = gtk_file_dialog_new();
    GtkFileFilter *filter = gtk_file_filter_new();
    gtk_file_filter_set_name(filter, "PDF");
    gtk_file_filter_add_suffix(filter, "pdf");
    gtk_file_dialog_set_default_filter(dialog, filter);
    gtk_file_dialog_open(dialog, window, NULL, on_picked, NULL);
    g_object_unref(filter);
    g_object_unref(dialog);
    return G_SOURCE_REMOVE;
}
static uint64_t host_pick_file(uint64_t out, uint64_t capacity, uint64_t unused) {
    (void)unused;
    g_mutex_lock(&pick_lock);
    pick_done = 0;
    g_idle_add(show_dialog, NULL);
    while (!pick_done) g_cond_wait(&pick_signal, &pick_lock);
    char *path = g_steal_pointer(&pick_path);
    g_mutex_unlock(&pick_lock);
    uint64_t len = path ? strlen(path) : 0;
    if (len > capacity) len = 0;
    if (len) memcpy((void *)(uintptr_t)out, path, len);
    g_free(path);
    return len;
}

/* `Host`: las funciones que llama Blood. */
static struct { uint64_t next_event, present, pick_file, wake, open, load_place, save_place, tell; } host_table;
static int program_argc;
static char **program_argv;
static GMutex start_lock;
static GCond start_signal;
static int window_wanted;

/* El visor pide la ventana. Los modos sin ventana no llegan aquí y GTK no se toca. */
static uint64_t host_open(uint64_t unused) {
    (void)unused;
    g_mutex_lock(&start_lock);
    window_wanted = 1;
    g_cond_signal(&start_signal);
    g_mutex_unlock(&start_lock);
    return 0;
}

static void *viewer_thread(void *arg) {
    (void)arg;
    uint64_t r = teseo_visor_run((uint64_t)program_argc, (uint64_t)(uintptr_t)program_argv,
                                 (uint64_t)(uintptr_t)&host_table);
    /* Si va bien no vuelve; aquí solo llega un trap. */
    exit(r < 256 ? 101 : (int)(r - 256));
}

static void on_scale(GObject *surface, GParamSpec *spec, gpointer data) {
    (void)surface, (void)spec, (void)data;
    report_size();
}

static int open_window(void) {
    g_set_prgname("teseo-visor");
    /* Los diálogos de GTK, en el idioma de los botones. */
    g_setenv("LANGUAGE", "es", TRUE);
    /* Los píxeles ya vienen hechos: pintar con la GPU solo añade memoria. */
    g_setenv("GSK_RENDERER", "cairo", FALSE);
    if (!gtk_init_check()) {
        g_printerr("teseo-visor: no hay pantalla donde abrir la ventana\n");
        return 0;
    }
    window = GTK_WINDOW(gtk_window_new());
    gtk_window_set_title(window, "Teseo");
    /* Que quepa entera, con sitio para las barras del escritorio. */
    int width = 1200, height = 800;
    GdkMonitor *monitor = g_list_model_get_item(gdk_display_get_monitors(gdk_display_get_default()), 0);
    if (monitor) {
        GdkRectangle screen;
        gdk_monitor_get_geometry(monitor, &screen);
        width = MAX(MIN(width, screen.width - 60), 400);
        height = MAX(MIN(height, screen.height - 130), 300);
        g_object_unref(monitor);
    }
    gtk_window_set_default_size(window, width, height);
    /* En Hyprland la barra de título la pone el compositor. */
    const char *desktop = g_getenv("XDG_CURRENT_DESKTOP");
    if (desktop && strstr(desktop, "Hyprland")) gtk_window_set_decorated(window, FALSE);
    view = g_object_new(tv_view_get_type(), NULL);
    gtk_window_set_child(window, ui_build());

    GtkEventController *keys = gtk_event_controller_key_new();
    input = gtk_im_multicontext_new();
    gtk_im_context_set_client_widget(input, view);
    gtk_im_context_set_use_preedit(input, FALSE);
    gtk_event_controller_key_set_im_context(GTK_EVENT_CONTROLLER_KEY(keys), input);
    g_signal_connect(input, "commit", G_CALLBACK(on_commit), keys);
    g_signal_connect(keys, "key-pressed", G_CALLBACK(on_key), NULL);
    g_signal_connect(keys, "modifiers", G_CALLBACK(on_modifiers), NULL);
    gtk_widget_add_controller(view, keys);
    g_signal_connect(window, "notify::is-active", G_CALLBACK(on_focus), NULL);

    GtkEventController *wheel = gtk_event_controller_scroll_new(GTK_EVENT_CONTROLLER_SCROLL_BOTH_AXES);
    g_signal_connect(wheel, "scroll", G_CALLBACK(on_scroll), NULL);
    gtk_widget_add_controller(view, wheel);
    GtkEventController *motion = gtk_event_controller_motion_new();
    g_signal_connect(motion, "motion", G_CALLBACK(on_motion), NULL);
    gtk_widget_add_controller(view, motion);
    GtkEventController *mouse = gtk_event_controller_legacy_new();
    g_signal_connect(mouse, "event", G_CALLBACK(on_button), NULL);
    gtk_widget_add_controller(view, mouse);
    GtkGesture *pinch = gtk_gesture_zoom_new();
    g_signal_connect(pinch, "begin", G_CALLBACK(on_pinch_begin), NULL);
    g_signal_connect(pinch, "scale-changed", G_CALLBACK(on_pinch), NULL);
    gtk_widget_add_controller(view, GTK_EVENT_CONTROLLER(pinch));
    GtkDropTarget *drop = gtk_drop_target_new(GDK_TYPE_FILE_LIST, GDK_ACTION_COPY);
    g_signal_connect(drop, "drop", G_CALLBACK(on_drop), NULL);
    gtk_widget_add_controller(view, GTK_EVENT_CONTROLLER(drop));

    g_signal_connect(window, "close-request", G_CALLBACK(on_close), NULL);
    g_unix_signal_add(SIGTERM, on_signal, NULL);
    g_unix_signal_add(SIGHUP, on_signal, NULL);
    g_unix_signal_add(SIGINT, on_signal, NULL);
    gtk_window_present(window);
    gtk_widget_grab_focus(view);
    g_signal_connect(gtk_native_get_surface(GTK_NATIVE(window)), "notify::scale", G_CALLBACK(on_scale), NULL);
    return 1;
}

int main(int argc, char **argv) {
    /* Como Rust: escribir en una tubería cerrada da un error, no una señal. */
    signal(SIGPIPE, SIG_IGN);
    program_argc = argc;
    program_argv = argv;
    host_table.next_event = (uint64_t)(uintptr_t)host_next_event;
    host_table.present = (uint64_t)(uintptr_t)host_present;
    host_table.pick_file = (uint64_t)(uintptr_t)host_pick_file;
    host_table.wake = (uint64_t)(uintptr_t)host_wake;
    host_table.open = (uint64_t)(uintptr_t)host_open;
    host_table.load_place = (uint64_t)(uintptr_t)host_load_place;
    host_table.save_place = (uint64_t)(uintptr_t)host_save_place;
    host_table.tell = (uint64_t)(uintptr_t)host_tell;
    /* El programa corre en su hilo, con 64 MiB de pila; el principal espera por si pide ventana. */
    pthread_attr_t attr;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 64 << 20);
    pthread_t thread;
    if (pthread_create(&thread, &attr, viewer_thread, NULL) != 0) return 101;
    pthread_attr_destroy(&attr);
    g_mutex_lock(&start_lock);
    while (!window_wanted) g_cond_wait(&start_signal, &start_lock);
    g_mutex_unlock(&start_lock);
    if (!open_window()) _exit(1);
    for (;;) g_main_context_iteration(NULL, TRUE);
}
