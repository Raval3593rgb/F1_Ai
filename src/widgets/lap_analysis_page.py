
import csv
import json
import sys
from pathlib import Path

import pyqtgraph as pg

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
)

from analysis.session_analyzer import SessionAnalyzer


class LapAnalysisPage(QWidget):
    """Страница анализа сессии и отдельных кругов."""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.analyzer = None

        # Прокручиваемая область
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(35, 30, 35, 30)
        layout.setSpacing(20)

        # Заголовок
        title = QLabel("Lap Analysis")
        title.setObjectName("pageTitle")
        layout.addWidget(title)

        # Открытие CSV
        file_row = QHBoxLayout()

        self.open_button = QPushButton("Open CSV")
        self.open_button.clicked.connect(self.open_csv)

        self.file_label = QLabel("No session selected")
        self.file_label.setWordWrap(True)

        file_row.addWidget(self.open_button)
        file_row.addWidget(self.file_label, 1)
        layout.addLayout(file_row)

        # Выбор круга
        lap_row = QHBoxLayout()

        lap_label = QLabel("SELECT LAP")
        lap_label.setStyleSheet(
            "color: #98A2B3; font-weight: bold;"
        )

        self.lap_combo = QComboBox()
        self.lap_combo.setMinimumHeight(38)
        self.lap_combo.setMinimumWidth(220)
        self.lap_combo.addItem("Full Session", None)
        self.lap_combo.setEnabled(False)

        self.lap_combo.currentIndexChanged.connect(
            self.on_lap_changed
        )

        lap_row.addWidget(lap_label)
        lap_row.addWidget(self.lap_combo)
        lap_row.addStretch()

        layout.addLayout(lap_row)


        # Информация о трассе и пилоте
        self.session_label = QLabel("SESSION INFORMATION")
        self.session_label.setStyleSheet(
            "color: #98A2B3; font-weight: bold;"
        )
        layout.addWidget(self.session_label)

        # Таблица официальных результатов кругов
        self.history_table = QTableWidget()
        self.history_table.setColumnCount(6)

        self.history_table.setHorizontalHeaderLabels([
            "LAP",
            "LAP TIME",
            "SECTOR 1",
            "SECTOR 2",
            "SECTOR 3",
            "STATUS",
        ])

        self.history_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )

        self.history_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )

        self.history_table.setStyleSheet("""
            QTableWidget {
                background-color: #181C25;
                alternate-background-color: #222836;
                gridline-color: #394252;
                color: #FFFFFF;
            }
        """)
        self.history_table.setMinimumHeight(150)
        self.history_table.setMaximumHeight(230)
        self.history_table.setAlternatingRowColors(True)

        layout.addWidget(self.history_table)


        # Информация о выбранном круге
        self.lap_info_label = QLabel(
            "Open a CSV file to analyze laps."
        )
        self.lap_info_label.setWordWrap(True)
        self.lap_info_label.setStyleSheet(
            "color: #98A2B3; font-size: 13px;"
        )

        layout.addWidget(self.lap_info_label)

        # Карточки статистики
        stats_grid = QGridLayout()
        stats_grid.setSpacing(15)

        self.stats_labels = {}

        stats = [
            ("max_speed", "MAX SPEED", "km/h"),
            ("avg_speed", "AVG SPEED", "km/h"),
            ("max_rpm", "MAX RPM", "RPM"),
            ("duration", "DURATION", "s"),
            ("samples", "SAMPLES", ""),
            ("fuel_start", "START FUEL", "kg"),
            ("fuel_end", "END FUEL", "kg"),
        ]

        for index, (key, name, unit) in enumerate(stats):

            card = QFrame()
            card.setObjectName("analysisCard")

            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(18, 15, 18, 15)

            name_label = QLabel(name)
            name_label.setObjectName("analysisCardTitle")

            value_label = QLabel("--")
            value_label.setObjectName("analysisCardValue")

            card_layout.addWidget(name_label)
            card_layout.addWidget(value_label)

            self.stats_labels[key] = (value_label, unit)

            stats_grid.addWidget(
                card, index // 3, index % 3
            )

        layout.addLayout(stats_grid)

        # Четыре графика остаются на своих местах
        self.speed_plot, self.speed_curves = (
            self.create_plot(
                "RECORDED SPEED",
                "Speed",
                "km/h",
                {"Speed": "#EF4444"},
            )
        )

        self.rpm_plot, self.rpm_curves = (
            self.create_plot(
                "ENGINE RPM",
                "RPM",
                "RPM",
                {"RPM": "#3B82F6"},
            )
        )

        self.fuel_plot, self.fuel_curves = (
            self.create_plot(
                "FUEL LEVEL",
                "Fuel",
                "kg",
                {"Fuel": "#F59E0B"},
            )
        )

        self.tyre_plot, self.tyre_curves = (
            self.create_plot(
                "TYRE SURFACE TEMPERATURE",
                "Temperature",
                "°C",
                {
                    "FL": "#22C55E",
                    "FR": "#F97316",
                    "RL": "#38BDF8",
                    "RR": "#A78BFA",
                },
            )
        )

        for plot in (
            self.speed_plot,
            self.rpm_plot,
            self.fuel_plot,
            self.tyre_plot,
        ):
            layout.addWidget(plot)

        layout.addStretch()

        scroll.setWidget(content)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(scroll)

        self.apply_page_style()

    def update_session_history(self):
        """Показывает официальные результаты кругов из JSON."""

        if self.analyzer is None:
            return

        metadata = self.analyzer.metadata

        session = metadata.get("session", {})
        driver = metadata.get("driver", {})

        # Выводим название трассы, режим и имя пилота
        self.session_label.setText(
            f"{session.get('track', 'Unknown Track')} | "
            f"{session.get('session_type', 'Unknown Session')} | "
            f"{driver.get('name', 'Unknown Driver')} | "
            f"{driver.get('team', 'Unknown Team')}"
        )

        # Получаем официальную историю кругов
        history = metadata.get("lap_history", {})
        laps = history.get("laps", [])

        self.history_table.setRowCount(len(laps))

        def format_time(seconds):
            """Переводит секунды в формат M:SS.mmm."""

            if seconds is None:
                return "--"

            minutes = int(seconds // 60)
            remaining = seconds % 60

            return f"{minutes}:{remaining:06.3f}"

        status_colors = {
            "VALID": "#56DF99",
            "INVALID": "#FF7979",
            "INCOMPLETE": "#B5BDCC",
        }
        best_by_column = {1: history.get("best_lap_number")}
        for sector in range(1, 4):
            key = f"best_sector{sector}_lap"
            best = history.get(key)
            if best is None:
                # В старых JSON нет номеров лучших секторов.
                time_key = f"sector{sector}_time_s"
                valid_key = f"sector{sector}_valid"
                candidates = (
                    lap for lap in laps
                    if lap.get(valid_key, lap.get("lap_valid", False))
                    and (lap.get(time_key) or 0) > 0
                )
                fastest = min(candidates, key=lambda lap: lap[time_key], default={})
                best = fastest.get("lap_number")
            best_by_column[sector + 1] = best

        for row_index, lap in enumerate(laps):

            # Круг считаем завершённым только при наличии
            # общего времени и времён всех трёх секторов
            completed = all(
                lap.get(key) is not None
                for key in (
                    "lap_time_s",
                    "sector1_time_s",
                    "sector2_time_s",
                    "sector3_time_s",
                )
            )

            if not completed:
                status = "INCOMPLETE"
            elif lap.get("lap_valid", False):
                status = "VALID"
            else:
                status = "INVALID"

            values = [
                str(lap["lap_number"]),
                format_time(lap.get("lap_time_s")),
                format_time(lap.get("sector1_time_s")),
                format_time(lap.get("sector2_time_s")),
                format_time(lap.get("sector3_time_s")),
                status,
            ]

            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 5:
                    item.setForeground(QColor(status_colors[status]))
                elif best_by_column.get(column) == lap["lap_number"] and value != "--":
                    if column == 1:
                        valid = status == "VALID"
                    else:
                        valid = lap.get(f"sector{column - 1}_valid", lap.get("lap_valid", False))
                    if valid:
                        item.setForeground(QColor("#D49BFF"))
                        font = item.font()
                        font.setBold(True)
                        item.setFont(font)
                        item.setToolTip("Best lap" if column == 1 else f"Best sector {column - 1}")
                self.history_table.setItem(
                    row_index, column, item
                )

    def create_plot(self, title, label, unit, series):
        """Создаёт график с одной или несколькими линиями."""

        plot = pg.PlotWidget()
        plot.setBackground("#1C2230")

        plot.setTitle(
            title,
            color="#FFFFFF",
            size="13pt"
        )

        plot.setLabel("bottom", "Time", units="s")
        plot.setLabel("left", label, units=unit)

        plot.showGrid(x=True, y=True, alpha=0.2)
        plot.setMinimumHeight(280)

        if len(series) > 1:
            plot.addLegend(offset=(10, 10))

        curves = {}

        for name, color in series.items():
            curves[name] = plot.plot(
                name=name,
                pen=pg.mkPen(color=color, width=2)
            )

        return plot, curves

    def open_csv(self):
        """Загружает записанную сессию."""

        if getattr(sys, "frozen", False):
            base_dir = Path(sys.executable).resolve().parent
        else:
            base_dir = Path(__file__).resolve().parents[2]

        initial_dir = base_dir / "data" / "sessions"

        filepath, _ = QFileDialog.getOpenFileName(
            self,
            "Select F1 Telemetry CSV",
            str(
                initial_dir
                if initial_dir.exists()
                else base_dir
            ),
            "CSV files (*.csv)"
        )

        if not filepath:
            return

        analyzer = SessionAnalyzer(filepath)

        try:
            count = analyzer.load()
            stats = analyzer.get_statistics()

        except (
            OSError,
            UnicodeError,
            csv.Error,
            json.JSONDecodeError,
            ValueError,
        ) as error:
            QMessageBox.warning(
                self, "CSV Error", str(error)
            )
            return

        if count == 0 or stats is None:
            QMessageBox.warning(
                self,
                "No Data",
                "CSV contains no valid telemetry samples."
            )
            return

        self.analyzer = analyzer
        self.update_session_history()
        self.file_label.setText(Path(filepath).name)

        # Заполняем список кругов
        # Отключаем сигнал на время обновления
        self.lap_combo.blockSignals(True)
        self.lap_combo.clear()

        self.lap_combo.addItem("Full Session", None)

        for lap in analyzer.laps:

            lap_id = lap["lap_id"]
            sample_count = len(lap["samples"])

            self.lap_combo.addItem(
                f"Lap {lap_id} — {sample_count} samples",
                lap_id
            )

        self.lap_combo.setCurrentIndex(0)
        self.lap_combo.setEnabled(
            len(analyzer.laps) > 0
        )
        self.lap_combo.blockSignals(False)

        # Показываем всю сессию
        self.refresh_analysis()

    def on_lap_changed(self, index):
        """Обрабатывает переключение между кругами."""

        if self.analyzer is None:
            return

        lap_id = self.lap_combo.currentData()

        self.analyzer.select_lap(lap_id)
        self.refresh_analysis()

    @staticmethod
    def format_distance(value):
        """Форматирует дистанцию для отображения."""

        import math

        if not math.isfinite(value):
            return "--"

        return f"{value:.1f}"

    def refresh_analysis(self):
        """Обновляет статистику и все четыре графика."""

        if self.analyzer is None:
            return

        stats = self.analyzer.get_statistics()

        if stats is None:
            return

        # Обновляем карточки статистики
        for key, (label, unit) in self.stats_labels.items():

            value = stats[key]

            if value is None:
                text = "--"

            elif key in ("samples", "max_rpm"):
                text = f"{value:.0f}"

            else:
                text = f"{value:.1f}"

            label.setText(
                f"{text} {unit}".strip()
            )

        # Показываем информацию о выбранном сегменте
        selected_lap = self.analyzer.get_selected_lap()

        if selected_lap is None:

            lap_count = len(self.analyzer.laps)

            self.lap_info_label.setText(
                f"Full Session | "
                f"{stats['samples']} samples | "
                f"{lap_count} detected segments"
            )

        else:

            first_distance = self.format_distance(
                selected_lap["first_distance"]
            )

            last_distance = self.format_distance(
                selected_lap["last_distance"]
            )

            self.lap_info_label.setText(
                f"Lap ID {selected_lap['lap_id']} | "
                f"Samples: {stats['samples']} | "
                f"Distance: {first_distance} m "
                f"→ {last_distance} m | "
                f"Completion not verified"
            )

        # Обновляем линии графиков
        self.set_curve(
            self.speed_curves["Speed"], "speed"
        )

        self.set_curve(
            self.rpm_curves["RPM"], "rpm"
        )

        self.set_curve(
            self.fuel_curves["Fuel"], "fuel"
        )

        for tyre in ("FL", "FR", "RL", "RR"):
            self.set_curve(
                self.tyre_curves[tyre],
                f"tyre_{tyre.lower()}"
            )

        # Автоматически подбираем масштаб графиков
        for plot in (
            self.speed_plot,
            self.rpm_plot,
            self.fuel_plot,
            self.tyre_plot,
        ):
            plot.enableAutoRange(x=True, y=True)

    def set_curve(self, curve, key):
        """Обновляет измерения на графике."""

        times, values = self.analyzer.get_series(key)
        curve.setData(times, values)

    def apply_page_style(self):
        """Оформление страницы Lap Analysis."""

        self.setStyleSheet("""
            QFrame#analysisCard {
                background-color: #1C2230;
                border: 1px solid #303849;
                border-radius: 12px;
            }

            QFrame#analysisCard QLabel {
                background-color: transparent;
                border: none;
            }

            QLabel#analysisCardTitle {
                color: #98A2B3;
                font-size: 13px;
                font-weight: bold;
            }

            QLabel#analysisCardValue {
                color: white;
                font-size: 28px;
                font-weight: bold;
            }

            QComboBox {
                background-color: #1C2230;
                color: white;
                border: 1px solid #303849;
                border-radius: 7px;
                padding: 7px;
            }

            QComboBox QAbstractItemView {
                background-color: #1C2230;
                color: white;
                selection-background-color: #303849;
            }
        """)
