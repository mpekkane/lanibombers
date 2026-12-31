.PHONY: all init complete server-init server client-init client map-editor clean

PYTHON ?= python
PYINSTALLER = $(PYTHON) -m PyInstaller

all: server client map-editor
init: server-init client-init
complete: init
	$(MAKE) all

server-init:
	$(PYINSTALLER) --onefile --windowed --name server --specpath build/specs \
		--additional-hooks-dir "$(CURDIR)/pyinstaller_hooks" --add-data "$(CURDIR)/cfg:cfg" \
		--add-data "$(CURDIR)/assets:assets" --add-data "$(CURDIR)/common/room_templates:common/room_templates" server.py

server:
	$(PYINSTALLER) server.spec

client-init:
	$(PYINSTALLER) --onefile --windowed --name gui_client --specpath build/specs \
		--additional-hooks-dir "$(CURDIR)/pyinstaller_hooks" --add-data "$(CURDIR)/cfg:cfg" \
		--add-data "$(CURDIR)/assets:assets" gui_client.py

client:
	$(PYINSTALLER) gui_client.spec

map-editor:
	$(PYINSTALLER) map_editor.spec

clean:
	rm -rf build
	rm -rf dist
