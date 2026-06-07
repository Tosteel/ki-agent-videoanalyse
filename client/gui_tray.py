# client/gui_tray.py
# python -m client.gui_tray


import sys
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QWidget, QMainWindow, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QTextEdit, QPushButton, QFileDialog,
    QTableWidget, QTableWidgetItem, QTabWidget, QMessageBox,
    QSpinBox, QCheckBox
)

# config.json liegt im gleichen Ordner wie gui_tray.py
CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("KI-Agent Videoanalyse")
        self.resize(1000, 750)

        self.config: dict = {}

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        self.init_tab_settings()
        self.init_tab_video_single()
        self.init_tab_csv_batch()

        self._load_config()
        self._apply_config_to_ui()

    # ======================================================================
    # TAB: EINSTELLUNGEN
    # ======================================================================
    def init_tab_settings(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.tabs.addTab(tab, "Einstellungen")

        # Server-URL
        row_server = QHBoxLayout()
        lbl_server = QLabel("Server-URL:")
        self.settings_server_input = QLineEdit()
        self.settings_server_input.setPlaceholderText("z. B. http://127.0.0.1:8000")
        row_server.addWidget(lbl_server)
        row_server.addWidget(self.settings_server_input)
        layout.addLayout(row_server)

        # API-Key
        row_api = QHBoxLayout()
        lbl_api = QLabel("API-Key:")
        self.settings_api_key_input = QLineEdit()
        self.settings_api_key_input.setPlaceholderText("API-Key für den Server")
        self.settings_api_key_input.setEchoMode(QLineEdit.Password)
        row_api.addWidget(lbl_api)
        row_api.addWidget(self.settings_api_key_input)
        layout.addLayout(row_api)

        # CSV-Feldtrenner
        row_delim = QHBoxLayout()
        lbl_delim = QLabel("CSV Feldtrenner:")
        self.settings_csv_delim_input = QLineEdit()
        self.settings_csv_delim_input.setPlaceholderText("z. B. , oder ;")
        row_delim.addWidget(lbl_delim)
        row_delim.addWidget(self.settings_csv_delim_input)
        layout.addLayout(row_delim)

        # Anzahl Keyframes
        row_kf = QHBoxLayout()
        lbl_kf = QLabel("Anzahl Keyframes:")
        self.settings_num_thumbs = QSpinBox()
        self.settings_num_thumbs.setMinimum(1)
        self.settings_num_thumbs.setMaximum(100)
        self.settings_num_thumbs.setValue(12)
        row_kf.addWidget(lbl_kf)
        row_kf.addWidget(self.settings_num_thumbs)
        layout.addLayout(row_kf)

        # Szenenwechsel-Erkennung
        self.settings_scene_detection = QCheckBox("Szenenwechsel-Erkennung verwenden")
        layout.addWidget(self.settings_scene_detection)

        # Speichern-Button
        self.btn_settings_save = QPushButton("Einstellungen speichern")
        layout.addWidget(self.btn_settings_save)

        layout.addStretch(1)

        self.btn_settings_save.clicked.connect(self._on_settings_save_clicked)

    def _on_settings_save_clicked(self):
        try:
            self._save_config_from_ui()
            QMessageBox.information(self, "OK", "Einstellungen gespeichert.")
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    # ======================================================================
    # TAB: VIDEOANALYSE (Single)
    # ======================================================================
    def init_tab_video_single(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.tabs.addTab(tab, "Videoanalyse (Single)")

        # Video-URL
        url_row = QHBoxLayout()
        url_label = QLabel("Video-URL:")
        self.video_url_input = QLineEdit()
        self.video_url_input.setPlaceholderText("https://www.youtube.com/...")
        url_row.addWidget(url_label)
        url_row.addWidget(self.video_url_input)
        layout.addLayout(url_row)

        # Prompt
        prompt_label = QLabel("Prompt:")
        self.video_prompt_input = QTextEdit()
        self.video_prompt_input.setPlaceholderText("Beschreibe, was analysiert werden soll …")
        layout.addWidget(prompt_label)
        layout.addWidget(self.video_prompt_input)

        # Spaltentabelle
        columns_label = QLabel("Ausgabespalten:")
        layout.addWidget(columns_label)

        self.columns_table = QTableWidget()
        self.columns_table.setColumnCount(2)
        self.columns_table.setHorizontalHeaderLabels(["Name", "Beschreibung"])
        self.columns_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.columns_table)

        col_buttons = QHBoxLayout()
        self.btn_add_column = QPushButton("Spalte hinzufügen")
        self.btn_del_column = QPushButton("Markierte Spalte löschen")
        col_buttons.addWidget(self.btn_add_column)
        col_buttons.addWidget(self.btn_del_column)
        layout.addLayout(col_buttons)

        self.btn_add_column.clicked.connect(self.add_column_single)
        self.btn_del_column.clicked.connect(self.delete_column_single)

        # Daten laden
        self.btn_video_load = QPushButton("Daten laden")
        layout.addWidget(self.btn_video_load)
        self.btn_video_load.clicked.connect(self._on_load_config_clicked)

        # Analyse starten
        self.btn_start_video_job = QPushButton("Analyse starten")
        layout.addWidget(self.btn_start_video_job)

        # Job-ID
        job_row = QHBoxLayout()
        job_label = QLabel("Job-ID:")
        self.video_job_id = QLineEdit()
        job_row.addWidget(job_label)
        job_row.addWidget(self.video_job_id)
        layout.addLayout(job_row)

        # Status + Download
        self.btn_check_video_status = QPushButton("Status prüfen")
        layout.addWidget(self.btn_check_video_status)

        self.btn_video_download = QPushButton("Ergebnis herunterladen")
        layout.addWidget(self.btn_video_download)

        # Status-Ausgabe
        self.video_status_output = QTextEdit()
        self.video_status_output.setReadOnly(True)
        layout.addWidget(self.video_status_output)

        # Logik
        self.btn_start_video_job.clicked.connect(self.start_video_job)
        self.btn_check_video_status.clicked.connect(self.check_video_status)
        self.btn_video_download.clicked.connect(self.download_video_result)

    def add_column_single(self):
        r = self.columns_table.rowCount()
        self.columns_table.insertRow(r)
        self.columns_table.setItem(r, 0, QTableWidgetItem(""))
        self.columns_table.setItem(r, 1, QTableWidgetItem(""))

    def delete_column_single(self):
        r = self.columns_table.currentRow()
        if r >= 0:
            self.columns_table.removeRow(r)

    def _collect_video_columns(self):
        from client.api import ColumnSpec
        cols = []
        for r in range(self.columns_table.rowCount()):
            name_item = self.columns_table.item(r, 0)
            desc_item = self.columns_table.item(r, 1)
            name = name_item.text().strip() if name_item else ""
            desc = desc_item.text().strip() if desc_item else ""
            if name:
                cols.append(ColumnSpec(name=name, description=desc))
        return cols

    def start_video_job(self):
        from client.api import ClientConfig, start_video_job as api_start_video_job

        try:
            # GUI -> config.json
            self._save_config_from_ui()

            cfg = ClientConfig.from_file(str(CONFIG_PATH))

            url = self.video_url_input.text().strip()
            prompt = self.video_prompt_input.toPlainText().strip()
            columns = self._collect_video_columns()

            if not url:
                QMessageBox.warning(self, "Fehler", "Bitte eine Video-URL eingeben.")
                return
            if not columns:
                QMessageBox.warning(self, "Fehler", "Bitte mindestens eine Spalte definieren.")
                return

            job_id = api_start_video_job(cfg, url, prompt, columns)
            self.video_job_id.setText(job_id)

            QMessageBox.information(self, "OK", f"Analyse gestartet.\nJob-ID:\n{job_id}")

        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    def check_video_status(self):
        from client.api import ClientConfig, get_job_status

        try:
            cfg = ClientConfig.from_file(str(CONFIG_PATH))
            job_id = self.video_job_id.text().strip()

            if not job_id:
                QMessageBox.warning(self, "Fehler", "Bitte eine Job-ID eingeben.")
                return

            status = get_job_status(cfg, job_id)
            self.video_status_output.setText(
                json.dumps(status, indent=2, ensure_ascii=False)
            )
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    def download_video_result(self):
        from client.api import ClientConfig, download_result

        try:
            cfg = ClientConfig.from_file(str(CONFIG_PATH))
            job_id = self.video_job_id.text().strip()

            if not job_id:
                QMessageBox.warning(self, "Fehler", "Bitte eine Job-ID eingeben.")
                return

            out_path, _ = QFileDialog.getSaveFileName(
                self,
                "CSV speichern",
                f"video_result_{job_id}.csv",
                "CSV (*.csv)"
            )
            if not out_path:
                return

            download_result(cfg, job_id, out_path)
            QMessageBox.information(self, "OK", "Ergebnis gespeichert.")
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    # ======================================================================
    # TAB: CSV-BATCH-ANALYSE
    # ======================================================================
    def init_tab_csv_batch(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.tabs.addTab(tab, "CSV-Batch-Analyse")

        # CSV-Datei
        csv_row = QHBoxLayout()
        lbl_csv = QLabel("CSV-Datei:")
        self.csv_file_input = QLineEdit()
        self.csv_file_input.setPlaceholderText("Pfad zur CSV-Datei")
        self.btn_csv_browse = QPushButton("Durchsuchen …")
        csv_row.addWidget(lbl_csv)
        csv_row.addWidget(self.csv_file_input)
        csv_row.addWidget(self.btn_csv_browse)
        layout.addLayout(csv_row)

        self.btn_csv_browse.clicked.connect(self._on_csv_browse)

        # URL-Spalte
        url_col_row = QHBoxLayout()
        lbl_url_col = QLabel("Spalte mit Video-URL:")
        self.csv_url_column_input = QLineEdit()
        self.csv_url_column_input.setPlaceholderText("z. B. video_url")
        url_col_row.addWidget(lbl_url_col)
        url_col_row.addWidget(self.csv_url_column_input)
        layout.addLayout(url_col_row)

        # Prompt
        lbl_csv_prompt = QLabel("Prompt:")
        self.csv_prompt_input = QTextEdit()
        self.csv_prompt_input.setPlaceholderText("Beschreibe, wie jede Zeile analysiert werden soll …")
        layout.addWidget(lbl_csv_prompt)
        layout.addWidget(self.csv_prompt_input)

        # Spaltentabelle
        lbl_csv_cols = QLabel("Ausgabespalten:")
        layout.addWidget(lbl_csv_cols)

        self.csv_columns_table = QTableWidget()
        self.csv_columns_table.setColumnCount(2)
        self.csv_columns_table.setHorizontalHeaderLabels(["Name", "Beschreibung"])
        self.csv_columns_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.csv_columns_table)

        csv_col_buttons = QHBoxLayout()
        self.btn_csv_add_column = QPushButton("Spalte hinzufügen")
        self.btn_csv_del_column = QPushButton("Markierte Spalte löschen")
        csv_col_buttons.addWidget(self.btn_csv_add_column)
        csv_col_buttons.addWidget(self.btn_csv_del_column)
        layout.addLayout(csv_col_buttons)

        self.btn_csv_add_column.clicked.connect(self.add_column_csv)
        self.btn_csv_del_column.clicked.connect(self.delete_column_csv)

        # Daten laden
        self.btn_csv_load = QPushButton("Daten laden")
        layout.addWidget(self.btn_csv_load)
        self.btn_csv_load.clicked.connect(self._on_load_config_clicked)

        # Batch-Analyse starten
        self.btn_start_csv_job = QPushButton("Batch-Analyse starten")
        layout.addWidget(self.btn_start_csv_job)

        # Job-ID
        csv_job_row = QHBoxLayout()
        lbl_csv_job = QLabel("Job-ID:")
        self.csv_job_id = QLineEdit()
        csv_job_row.addWidget(lbl_csv_job)
        csv_job_row.addWidget(self.csv_job_id)
        layout.addLayout(csv_job_row)

        # Status / Download
        self.btn_check_csv_status = QPushButton("Status prüfen")
        layout.addWidget(self.btn_check_csv_status)

        self.btn_csv_download = QPushButton("Ergebnis herunterladen")
        layout.addWidget(self.btn_csv_download)

        self.csv_status_output = QTextEdit()
        self.csv_status_output.setReadOnly(True)
        layout.addWidget(self.csv_status_output)

        # Logik
        self.btn_start_csv_job.clicked.connect(self.start_csv_job)
        self.btn_check_csv_status.clicked.connect(self.check_csv_status)
        self.btn_csv_download.clicked.connect(self.download_csv_result)

    def _on_csv_browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "CSV auswählen",
            "",
            "CSV (*.csv)"
        )
        if path:
            self.csv_file_input.setText(path)

    def add_column_csv(self):
        r = self.csv_columns_table.rowCount()
        self.csv_columns_table.insertRow(r)
        self.csv_columns_table.setItem(r, 0, QTableWidgetItem(""))
        self.csv_columns_table.setItem(r, 1, QTableWidgetItem(""))

    def delete_column_csv(self):
        r = self.csv_columns_table.currentRow()
        if r >= 0:
            self.csv_columns_table.removeRow(r)

    def _collect_csv_columns(self):
        from client.api import ColumnSpec
        cols = []
        for r in range(self.csv_columns_table.rowCount()):
            name_item = self.csv_columns_table.item(r, 0)
            desc_item = self.csv_columns_table.item(r, 1)
            name = name_item.text().strip() if name_item else ""
            desc = desc_item.text().strip() if desc_item else ""
            if name:
                cols.append(ColumnSpec(name=name, description=desc))
        return cols

    def start_csv_job(self):
        from pathlib import Path
        from client.api import ClientConfig, start_csv_job as api_start_csv_job

        try:
            self._save_config_from_ui()

            cfg = ClientConfig.from_file(str(CONFIG_PATH))

            csv_path_str = self.csv_file_input.text().strip()
            url_column = self.csv_url_column_input.text().strip()
            prompt = self.csv_prompt_input.toPlainText().strip()
            columns = self._collect_csv_columns()

            if not csv_path_str:
                QMessageBox.warning(self, "Fehler", "Bitte eine CSV-Datei auswählen.")
                return
            if not Path(csv_path_str).exists():
                QMessageBox.warning(self, "Fehler", "Die angegebene CSV-Datei existiert nicht.")
                return
            if not url_column:
                QMessageBox.warning(self, "Fehler", "Bitte die Spalte mit der Video-URL angeben.")
                return
            if not columns:
                QMessageBox.warning(self, "Fehler", "Bitte mindestens eine Ausgabespalte definieren.")
                return

            job_id = api_start_csv_job(cfg, csv_path_str, url_column, prompt, columns)
            self.csv_job_id.setText(job_id)

            QMessageBox.information(self, "OK", f"Batch-Analyse gestartet.\nJob-ID:\n{job_id}")

        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    def check_csv_status(self):
        from client.api import ClientConfig, get_job_status

        try:
            cfg = ClientConfig.from_file(str(CONFIG_PATH))
            job_id = self.csv_job_id.text().strip()

            if not job_id:
                QMessageBox.warning(self, "Fehler", "Bitte eine Job-ID eingeben.")
                return

            status = get_job_status(cfg, job_id)
            self.csv_status_output.setText(
                json.dumps(status, indent=2, ensure_ascii=False)
            )
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    def download_csv_result(self):
        from client.api import ClientConfig, download_result

        try:
            cfg = ClientConfig.from_file(str(CONFIG_PATH))
            job_id = self.csv_job_id.text().strip()

            if not job_id:
                QMessageBox.warning(self, "Fehler", "Bitte eine Job-ID eingeben.")
                return

            out_path, _ = QFileDialog.getSaveFileName(
                self,
                "CSV speichern",
                f"video_batch_result_{job_id}.csv",
                "CSV (*.csv)"
            )
            if not out_path:
                return

            download_result(cfg, job_id, out_path)
            QMessageBox.information(self, "OK", "Ergebnis gespeichert.")
        except Exception as exc:
            QMessageBox.critical(self, "Fehler", str(exc))

    # ======================================================================
    # KONFIGURATION LADEN / SPEICHERN
    # ======================================================================
    def _load_config(self):
        default_config = {
            "server": "http://127.0.0.1:8000",
            "api_key": "",
            "csv_delimiter": ",",
            "num_thumbnails": 12,
            "use_scene_detection": False,
            "video": {
                "url": "",
                "prompt": "",
                "columns": [],
            },
            "csv_batch": {
                "file_path": "",
                "url_column": "",
                "prompt": "",
                "columns": [],
            },
        }

        cfg = default_config
        if CONFIG_PATH.exists():
            try:
                with CONFIG_PATH.open("r", encoding="utf-8") as f:
                    raw = json.load(f)

                cfg["server"] = raw.get("server", cfg["server"])
                cfg["api_key"] = raw.get("api_key", cfg["api_key"])
                cfg["csv_delimiter"] = raw.get("csv_delimiter", cfg["csv_delimiter"])
                cfg["num_thumbnails"] = raw.get("num_thumbnails", cfg["num_thumbnails"])
                cfg["use_scene_detection"] = raw.get("use_scene_detection", cfg["use_scene_detection"])

                if isinstance(raw.get("video"), dict):
                    v = cfg["video"].copy()
                    v.update(raw["video"])
                    cfg["video"] = v

                if isinstance(raw.get("csv_batch"), dict):
                    b = cfg["csv_batch"].copy()
                    b.update(raw["csv_batch"])
                    cfg["csv_batch"] = b

            except Exception as exc:
                print(f"Warnung: config.json konnte nicht gelesen werden: {exc}")

        self.config = cfg

    def _apply_config_to_ui(self):
        cfg = self.config

        # Einstellungen
        self.settings_server_input.setText(cfg.get("server", ""))
        self.settings_api_key_input.setText(cfg.get("api_key", ""))
        self.settings_csv_delim_input.setText(cfg.get("csv_delimiter", ","))
        self.settings_num_thumbs.setValue(int(cfg.get("num_thumbnails", 12)))
        self.settings_scene_detection.setChecked(bool(cfg.get("use_scene_detection", False)))

        # Video (Single)
        video_cfg = cfg.get("video", {})
        self.video_url_input.setText(video_cfg.get("url", ""))
        self.video_prompt_input.setPlainText(video_cfg.get("prompt", ""))

        self.columns_table.setRowCount(0)
        for col in video_cfg.get("columns", []):
            r = self.columns_table.rowCount()
            self.columns_table.insertRow(r)
            self.columns_table.setItem(r, 0, QTableWidgetItem(col.get("name", "")))
            self.columns_table.setItem(r, 1, QTableWidgetItem(col.get("description", "")))

        # CSV-Batch
        batch_cfg = cfg.get("csv_batch", {})
        self.csv_file_input.setText(batch_cfg.get("file_path", ""))
        self.csv_url_column_input.setText(batch_cfg.get("url_column", ""))
        self.csv_prompt_input.setPlainText(batch_cfg.get("prompt", ""))

        self.csv_columns_table.setRowCount(0)
        for col in batch_cfg.get("columns", []):
            r = self.csv_columns_table.rowCount()
            self.csv_columns_table.insertRow(r)
            self.csv_columns_table.setItem(r, 0, QTableWidgetItem(col.get("name", "")))
            self.csv_columns_table.setItem(r, 1, QTableWidgetItem(col.get("description", "")))

    def _save_config_from_ui(self):
        cfg = {
            "server": self.settings_server_input.text().strip(),
            "api_key": self.settings_api_key_input.text().strip(),
            "csv_delimiter": self.settings_csv_delim_input.text().strip() or ",",
            "num_thumbnails": int(self.settings_num_thumbs.value()),
            "use_scene_detection": bool(self.settings_scene_detection.isChecked()),
            "video": {
                "url": self.video_url_input.text().strip(),
                "prompt": self.video_prompt_input.toPlainText().strip(),
                "columns": [],
            },
            "csv_batch": {
                "file_path": self.csv_file_input.text().strip(),
                "url_column": self.csv_url_column_input.text().strip(),
                "prompt": self.csv_prompt_input.toPlainText().strip(),
                "columns": [],
            },
        }

        # Video-Spalten
        for r in range(self.columns_table.rowCount()):
            name_item = self.columns_table.item(r, 0)
            desc_item = self.columns_table.item(r, 1)
            name = name_item.text().strip() if name_item else ""
            desc = desc_item.text().strip() if desc_item else ""
            if name:
                cfg["video"]["columns"].append({"name": name, "description": desc})

        # CSV-Batch-Spalten
        for r in range(self.csv_columns_table.rowCount()):
            name_item = self.csv_columns_table.item(r, 0)
            desc_item = self.csv_columns_table.item(r, 1)
            name = name_item.text().strip() if name_item else ""
            desc = desc_item.text().strip() if desc_item else ""
            if name:
                cfg["csv_batch"]["columns"].append({"name": name, "description": desc})

        self.config = cfg
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with CONFIG_PATH.open("w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)

    def _on_load_config_clicked(self):
        self._load_config()
        self._apply_config_to_ui()
        QMessageBox.information(self, "OK", "Daten aus config.json geladen.")


def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
