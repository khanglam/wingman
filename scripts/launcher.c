// Keep the native bundle identity while running Wingman in the project's Python environment.
#include <Python.h>
#include <unistd.h>

#ifndef WINGMAN_ENTRY
#define WINGMAN_ENTRY \
    "import os, sys, pathlib\n" \
    "logs = pathlib.Path.home() / '.wingman' / 'logs'\n" \
    "logs.mkdir(mode=0o700, parents=True, exist_ok=True)\n" \
    "with (logs / 'app.out').open('a') as output:\n" \
    "    os.dup2(output.fileno(), 1)\n" \
    "    os.dup2(output.fileno(), 2)\n" \
    "sys.path.insert(0, os.path.abspath('src'))\n" \
    "from wingman.__main__ import main\n" \
    "main()\n"
#endif

int main(void) {
    if (chdir(WINGMAN_REPO) != 0) {
        perror("Cannot open Wingman project");
        return 1;
    }
    char *args[] = {WINGMAN_REPO "/.venv/bin/python", "-I", "-c", WINGMAN_ENTRY, "live", NULL};
    return Py_BytesMain(5, args);
}
