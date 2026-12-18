/*
 * Wingman.app's main executable. It IS the process that macOS sees: it embeds the bundled Python
 * (libpython is linked from ../lib) and runs it in place, so Screen Recording / Accessibility are granted to
 * this one signed program and not to a shared python3.12.
 *
 *   Wingman                     ->  python -m wingman <DEFAULT_CMD>      (what a double click does)
 *   Wingman doctor --json       ->  python -m wingman doctor --json      (any non-interpreter first argument)
 *   Wingman -m wingman.capture_helper ...  ->  plain interpreter          (-m, -c, -I, -E, -S, -u first)
 *
 * The last form is what src/wingman/pixels.py CaptureHelper relies on: it copies sys.executable (this file) to
 * a private path and starts "<copy> -m wingman.capture_helper". macOS 27 lets only one process per executable
 * path capture, so the helper must be this same program under another path, started like a plain interpreter.
 */
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef DEFAULT_CMD
#define DEFAULT_CMD "live"
#endif

extern int Py_BytesMain(int argc, char **argv);

static int is_interpreter_flag(const char *a) {
    static const char *flags[] = {"-m", "-c", "-I", "-E", "-S", "-u", "-B", "-X", "-W", "-V", "--version", NULL};
    for (int i = 0; flags[i]; i++)
        if (strcmp(a, flags[i]) == 0) return 1;
    return 0;
}

int main(int argc, char **argv) {
    /* Never write bytecode into the signed bundle; it is precompiled at build time. */
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    setenv("PYTHONNOUSERSITE", "1", 1);

    char **av;
    int n = 0;
    if (argc > 1 && is_interpreter_flag(argv[1])) {
        return Py_BytesMain(argc, argv);
    }
    av = calloc((size_t)argc + 4, sizeof(char *));
    if (!av) return 1;
    av[n++] = argv[0];
    av[n++] = "-m";
    av[n++] = "wingman";
    int i = 1;
    /* Launch Services may add -psn_0_N (old macOS) or -NSDocumentRevisionsDebugMode; drop them. */
    while (i < argc && strncmp(argv[i], "-psn_", 5) == 0) i++;
    if (i >= argc) av[n++] = DEFAULT_CMD;
    while (i < argc) av[n++] = argv[i++];
    av[n] = NULL;
    /* A GUI launch starts in "/"; the app keeps its state under the home directory. */
    char cwd[8];
    if (getcwd(cwd, sizeof cwd) && strcmp(cwd, "/") == 0) {
        const char *home = getenv("HOME");
        if (home) (void)chdir(home);
    }
    return Py_BytesMain(n, av);
}
