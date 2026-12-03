# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'dialog_param_inputs.ui'
##
## Created by: Qt User Interface Compiler version 6.12.1
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (QCoreApplication, QDate, QDateTime, QLocale,
    QMetaObject, QObject, QPoint, QRect,
    QSize, QTime, QUrl, Qt)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QCursor,
    QFont, QFontDatabase, QGradient, QIcon,
    QImage, QKeySequence, QLinearGradient, QPainter,
    QPalette, QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QCheckBox, QDialog,
    QDialogButtonBox, QFormLayout, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListView,
    QListWidget, QListWidgetItem, QSizePolicy, QSpacerItem,
    QStackedWidget, QTabWidget, QTextBrowser, QTextEdit,
    QToolButton, QVBoxLayout, QWidget)

from pyside_widgets import (DecimalSpinBox, EnumComboBox)
from . import rc_resources

class Ui_paramDialog(object):
    def setupUi(self, paramDialog):
        if not paramDialog.objectName():
            paramDialog.setObjectName(u"paramDialog")
        paramDialog.resize(760, 430)
        self.gridLayout_3 = QGridLayout(paramDialog)
        self.gridLayout_3.setObjectName(u"gridLayout_3")
        self.formLayout_config = QFormLayout()
        self.formLayout_config.setObjectName(u"formLayout_config")
        self.label_config_name = QLabel(paramDialog)
        self.label_config_name.setObjectName(u"label_config_name")

        self.formLayout_config.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_config_name)

        self.config_name = QLineEdit(paramDialog)
        self.config_name.setObjectName(u"config_name")
        self.config_name.setMaxLength(80)

        self.formLayout_config.setWidget(0, QFormLayout.ItemRole.FieldRole, self.config_name)

        self.label_config_description = QLabel(paramDialog)
        self.label_config_description.setObjectName(u"label_config_description")

        self.formLayout_config.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_config_description)

        self.config_description = QLineEdit(paramDialog)
        self.config_description.setObjectName(u"config_description")
        self.config_description.setMaxLength(300)

        self.formLayout_config.setWidget(1, QFormLayout.ItemRole.FieldRole, self.config_description)

        self.config_template_note = QLabel(paramDialog)
        self.config_template_note.setObjectName(u"config_template_note")
        self.config_template_note.setWordWrap(True)

        self.formLayout_config.setWidget(2, QFormLayout.ItemRole.FieldRole, self.config_template_note)


        self.gridLayout_3.addLayout(self.formLayout_config, 0, 0, 1, 1)

        self.tab_widget_params = QTabWidget(paramDialog)
        self.tab_widget_params.setObjectName(u"tab_widget_params")
        self.tab_processing = QWidget()
        self.tab_processing.setObjectName(u"tab_processing")
        self.gridLayout = QGridLayout(self.tab_processing)
        self.gridLayout.setObjectName(u"gridLayout")
        self.sf_steps_groupBox = QGroupBox(self.tab_processing)
        self.sf_steps_groupBox.setObjectName(u"sf_steps_groupBox")
        self.sf_steps_groupBox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verticalLayout_steps = QVBoxLayout(self.sf_steps_groupBox)
        self.verticalLayout_steps.setObjectName(u"verticalLayout_steps")
        self.sf_steps = QListWidget(self.sf_steps_groupBox)
        self.sf_steps.setObjectName(u"sf_steps")
        self.sf_steps.setMinimumSize(QSize(230, 0))
        self.sf_steps.setAlternatingRowColors(True)

        self.verticalLayout_steps.addWidget(self.sf_steps)

        self.horizontalLayout_steps = QHBoxLayout()
        self.horizontalLayout_steps.setObjectName(u"horizontalLayout_steps")
        self.sf_add_step = QToolButton(self.sf_steps_groupBox)
        self.sf_add_step.setObjectName(u"sf_add_step")
        icon = QIcon()
        iconThemeName = u"Add"
        if QIcon.hasThemeIcon(iconThemeName):
            icon = QIcon.fromTheme(iconThemeName)
        else:
            icon.addFile(u":/icons/Add.svg", QSize(), QIcon.Mode.Normal, QIcon.State.Off)

        self.sf_add_step.setIcon(icon)

        self.horizontalLayout_steps.addWidget(self.sf_add_step)

        self.sf_remove_step = QToolButton(self.sf_steps_groupBox)
        self.sf_remove_step.setObjectName(u"sf_remove_step")
        icon1 = QIcon()
        iconThemeName = u"Delete"
        if QIcon.hasThemeIcon(iconThemeName):
            icon1 = QIcon.fromTheme(iconThemeName)
        else:
            icon1.addFile(u":/icons/Delete.svg", QSize(), QIcon.Mode.Normal, QIcon.State.Off)

        self.sf_remove_step.setIcon(icon1)

        self.horizontalLayout_steps.addWidget(self.sf_remove_step)

        self.sf_move_up = QToolButton(self.sf_steps_groupBox)
        self.sf_move_up.setObjectName(u"sf_move_up")
        icon2 = QIcon()
        iconThemeName = u"ChevronUp"
        if QIcon.hasThemeIcon(iconThemeName):
            icon2 = QIcon.fromTheme(iconThemeName)
        else:
            icon2.addFile(u":/icons/ChevronUp.svg", QSize(), QIcon.Mode.Normal, QIcon.State.Off)

        self.sf_move_up.setIcon(icon2)

        self.horizontalLayout_steps.addWidget(self.sf_move_up)

        self.sf_move_down = QToolButton(self.sf_steps_groupBox)
        self.sf_move_down.setObjectName(u"sf_move_down")
        icon3 = QIcon()
        iconThemeName = u"ChevronDown"
        if QIcon.hasThemeIcon(iconThemeName):
            icon3 = QIcon.fromTheme(iconThemeName)
        else:
            icon3.addFile(u":/icons/ChevronDown.svg", QSize(), QIcon.Mode.Normal, QIcon.State.Off)

        self.sf_move_down.setIcon(icon3)

        self.horizontalLayout_steps.addWidget(self.sf_move_down)

        self.horizontalSpacer_steps = QSpacerItem(20, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_steps.addItem(self.horizontalSpacer_steps)


        self.verticalLayout_steps.addLayout(self.horizontalLayout_steps)


        self.gridLayout.addWidget(self.sf_steps_groupBox, 0, 0, 1, 1)

        self.sf_groupBox = QGroupBox(self.tab_processing)
        self.sf_groupBox.setObjectName(u"sf_groupBox")
        self.sf_groupBox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sf_groupBox.setFlat(False)
        self.formLayout_2 = QFormLayout(self.sf_groupBox)
        self.formLayout_2.setObjectName(u"formLayout_2")
        self.label = QLabel(self.sf_groupBox)
        self.label.setObjectName(u"label")

        self.formLayout_2.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label)

        self.sf_method = EnumComboBox(self.sf_groupBox)
        self.sf_method.setObjectName(u"sf_method")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.sf_method.sizePolicy().hasHeightForWidth())
        self.sf_method.setSizePolicy(sizePolicy)

        self.formLayout_2.setWidget(0, QFormLayout.ItemRole.FieldRole, self.sf_method)

        self.label_3 = QLabel(self.sf_groupBox)
        self.label_3.setObjectName(u"label_3")

        self.formLayout_2.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_3)

        self.sf_lower_cutoff = DecimalSpinBox(self.sf_groupBox)
        self.sf_lower_cutoff.setObjectName(u"sf_lower_cutoff")

        self.formLayout_2.setWidget(1, QFormLayout.ItemRole.FieldRole, self.sf_lower_cutoff)

        self.label_4 = QLabel(self.sf_groupBox)
        self.label_4.setObjectName(u"label_4")

        self.formLayout_2.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_4)

        self.sf_upper_cutoff = DecimalSpinBox(self.sf_groupBox)
        self.sf_upper_cutoff.setObjectName(u"sf_upper_cutoff")

        self.formLayout_2.setWidget(2, QFormLayout.ItemRole.FieldRole, self.sf_upper_cutoff)

        self.label_5 = QLabel(self.sf_groupBox)
        self.label_5.setObjectName(u"label_5")

        self.formLayout_2.setWidget(3, QFormLayout.ItemRole.LabelRole, self.label_5)

        self.sf_order = DecimalSpinBox(self.sf_groupBox)
        self.sf_order.setObjectName(u"sf_order")

        self.formLayout_2.setWidget(3, QFormLayout.ItemRole.FieldRole, self.sf_order)

        self.label_6 = QLabel(self.sf_groupBox)
        self.label_6.setObjectName(u"label_6")

        self.formLayout_2.setWidget(4, QFormLayout.ItemRole.LabelRole, self.label_6)

        self.sf_window_size = DecimalSpinBox(self.sf_groupBox)
        self.sf_window_size.setObjectName(u"sf_window_size")

        self.formLayout_2.setWidget(4, QFormLayout.ItemRole.FieldRole, self.sf_window_size)

        self.label_7 = QLabel(self.sf_groupBox)
        self.label_7.setObjectName(u"label_7")

        self.formLayout_2.setWidget(5, QFormLayout.ItemRole.LabelRole, self.label_7)

        self.sf_powerline = DecimalSpinBox(self.sf_groupBox)
        self.sf_powerline.setObjectName(u"sf_powerline")

        self.formLayout_2.setWidget(5, QFormLayout.ItemRole.FieldRole, self.sf_powerline)


        self.gridLayout.addWidget(self.sf_groupBox, 0, 1, 1, 1)

        self.std_groupBox = QGroupBox(self.tab_processing)
        self.std_groupBox.setObjectName(u"std_groupBox")
        self.std_groupBox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.formLayout_3 = QFormLayout(self.std_groupBox)
        self.formLayout_3.setObjectName(u"formLayout_3")
        self.label_10 = QLabel(self.std_groupBox)
        self.label_10.setObjectName(u"label_10")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(0)
        sizePolicy1.setHeightForWidth(self.label_10.sizePolicy().hasHeightForWidth())
        self.label_10.setSizePolicy(sizePolicy1)
        self.label_10.setMinimumSize(QSize(0, 24))

        self.formLayout_3.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_10)

        self.std_rolling_window = QCheckBox(self.std_groupBox)
        self.std_rolling_window.setObjectName(u"std_rolling_window")
        self.std_rolling_window.setMinimumSize(QSize(0, 24))

        self.formLayout_3.setWidget(1, QFormLayout.ItemRole.FieldRole, self.std_rolling_window)

        self.label_9 = QLabel(self.std_groupBox)
        self.label_9.setObjectName(u"label_9")
        sizePolicy1.setHeightForWidth(self.label_9.sizePolicy().hasHeightForWidth())
        self.label_9.setSizePolicy(sizePolicy1)
        self.label_9.setMinimumSize(QSize(0, 24))

        self.formLayout_3.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_9)

        self.std_window_size = DecimalSpinBox(self.std_groupBox)
        self.std_window_size.setObjectName(u"std_window_size")
        self.std_window_size.setEnabled(False)
        sizePolicy.setHeightForWidth(self.std_window_size.sizePolicy().hasHeightForWidth())
        self.std_window_size.setSizePolicy(sizePolicy)

        self.formLayout_3.setWidget(2, QFormLayout.ItemRole.FieldRole, self.std_window_size)

        self.std_method = EnumComboBox(self.std_groupBox)
        self.std_method.setObjectName(u"std_method")
        sizePolicy.setHeightForWidth(self.std_method.sizePolicy().hasHeightForWidth())
        self.std_method.setSizePolicy(sizePolicy)

        self.formLayout_3.setWidget(0, QFormLayout.ItemRole.FieldRole, self.std_method)

        self.label_2 = QLabel(self.std_groupBox)
        self.label_2.setObjectName(u"label_2")

        self.formLayout_3.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_2)


        self.gridLayout.addWidget(self.std_groupBox, 0, 2, 1, 1)

        self.tab_widget_params.addTab(self.tab_processing, "")
        self.tab_peak = QWidget()
        self.tab_peak.setObjectName(u"tab_peak")
        self.gridLayout_2 = QGridLayout(self.tab_peak)
        self.gridLayout_2.setObjectName(u"gridLayout_2")
        self.peak_steps_groupBox = QGroupBox(self.tab_peak)
        self.peak_steps_groupBox.setObjectName(u"peak_steps_groupBox")
        self.peak_steps_groupBox.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verticalLayout_peak_steps = QVBoxLayout(self.peak_steps_groupBox)
        self.verticalLayout_peak_steps.setObjectName(u"verticalLayout_peak_steps")
        self.peak_steps = QListWidget(self.peak_steps_groupBox)
        self.peak_steps.setObjectName(u"peak_steps")
        self.peak_steps.setMinimumSize(QSize(230, 0))
        self.peak_steps.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.peak_steps.setAlternatingRowColors(True)
        self.peak_steps.setResizeMode(QListView.ResizeMode.Adjust)
        self.peak_steps.setWordWrap(True)

        self.verticalLayout_peak_steps.addWidget(self.peak_steps)

        self.horizontalLayout_peak_steps = QHBoxLayout()
        self.horizontalLayout_peak_steps.setObjectName(u"horizontalLayout_peak_steps")
        self.peak_add_step = QToolButton(self.peak_steps_groupBox)
        self.peak_add_step.setObjectName(u"peak_add_step")
        self.peak_add_step.setIcon(icon)

        self.horizontalLayout_peak_steps.addWidget(self.peak_add_step)

        self.peak_remove_step = QToolButton(self.peak_steps_groupBox)
        self.peak_remove_step.setObjectName(u"peak_remove_step")
        self.peak_remove_step.setIcon(icon1)

        self.horizontalLayout_peak_steps.addWidget(self.peak_remove_step)

        self.peak_move_up = QToolButton(self.peak_steps_groupBox)
        self.peak_move_up.setObjectName(u"peak_move_up")
        self.peak_move_up.setIcon(icon2)

        self.horizontalLayout_peak_steps.addWidget(self.peak_move_up)

        self.peak_move_down = QToolButton(self.peak_steps_groupBox)
        self.peak_move_down.setObjectName(u"peak_move_down")
        self.peak_move_down.setIcon(icon3)

        self.horizontalLayout_peak_steps.addWidget(self.peak_move_down)

        self.horizontalSpacer_peak_steps = QSpacerItem(20, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.horizontalLayout_peak_steps.addItem(self.horizontalSpacer_peak_steps)


        self.verticalLayout_peak_steps.addLayout(self.horizontalLayout_peak_steps)


        self.gridLayout_2.addWidget(self.peak_steps_groupBox, 0, 0, 1, 1)

        self.groupBox_2 = QGroupBox(self.tab_peak)
        self.groupBox_2.setObjectName(u"groupBox_2")
        sizePolicy2 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sizePolicy2.setHorizontalStretch(1)
        sizePolicy2.setVerticalStretch(0)
        sizePolicy2.setHeightForWidth(self.groupBox_2.sizePolicy().hasHeightForWidth())
        self.groupBox_2.setSizePolicy(sizePolicy2)
        self.groupBox_2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verticalLayout_3 = QVBoxLayout(self.groupBox_2)
        self.verticalLayout_3.setObjectName(u"verticalLayout_3")
        self.horizontalLayout_peak_method = QHBoxLayout()
        self.horizontalLayout_peak_method.setObjectName(u"horizontalLayout_peak_method")
        self.detectionMethodLabel = QLabel(self.groupBox_2)
        self.detectionMethodLabel.setObjectName(u"detectionMethodLabel")
        sizePolicy3 = QSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        sizePolicy3.setHorizontalStretch(0)
        sizePolicy3.setVerticalStretch(0)
        sizePolicy3.setHeightForWidth(self.detectionMethodLabel.sizePolicy().hasHeightForWidth())
        self.detectionMethodLabel.setSizePolicy(sizePolicy3)

        self.horizontalLayout_peak_method.addWidget(self.detectionMethodLabel)

        self.peak_method = EnumComboBox(self.groupBox_2)
        self.peak_method.setObjectName(u"peak_method")

        self.horizontalLayout_peak_method.addWidget(self.peak_method)


        self.verticalLayout_3.addLayout(self.horizontalLayout_peak_method)

        self.stacked_widget_peak = QStackedWidget(self.groupBox_2)
        self.stacked_widget_peak.setObjectName(u"stacked_widget_peak")
        self.page_peak_ppg_elgendi = QWidget()
        self.page_peak_ppg_elgendi.setObjectName(u"page_peak_ppg_elgendi")
        self.formLayout = QFormLayout(self.page_peak_ppg_elgendi)
        self.formLayout.setObjectName(u"formLayout")
        self.label_11 = QLabel(self.page_peak_ppg_elgendi)
        self.label_11.setObjectName(u"label_11")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_11)

        self.peak_ppg_elgendi_peakwindow = DecimalSpinBox(self.page_peak_ppg_elgendi)
        self.peak_ppg_elgendi_peakwindow.setObjectName(u"peak_ppg_elgendi_peakwindow")

        self.formLayout.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_ppg_elgendi_peakwindow)

        self.label_12 = QLabel(self.page_peak_ppg_elgendi)
        self.label_12.setObjectName(u"label_12")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_12)

        self.peak_ppg_elgendi_beatwindow = DecimalSpinBox(self.page_peak_ppg_elgendi)
        self.peak_ppg_elgendi_beatwindow.setObjectName(u"peak_ppg_elgendi_beatwindow")

        self.formLayout.setWidget(1, QFormLayout.ItemRole.FieldRole, self.peak_ppg_elgendi_beatwindow)

        self.label_13 = QLabel(self.page_peak_ppg_elgendi)
        self.label_13.setObjectName(u"label_13")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_13)

        self.peak_ppg_elgendi_beatoffset = DecimalSpinBox(self.page_peak_ppg_elgendi)
        self.peak_ppg_elgendi_beatoffset.setObjectName(u"peak_ppg_elgendi_beatoffset")

        self.formLayout.setWidget(2, QFormLayout.ItemRole.FieldRole, self.peak_ppg_elgendi_beatoffset)

        self.label_14 = QLabel(self.page_peak_ppg_elgendi)
        self.label_14.setObjectName(u"label_14")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.LabelRole, self.label_14)

        self.peak_ppg_elgendi_mindelay = DecimalSpinBox(self.page_peak_ppg_elgendi)
        self.peak_ppg_elgendi_mindelay.setObjectName(u"peak_ppg_elgendi_mindelay")

        self.formLayout.setWidget(3, QFormLayout.ItemRole.FieldRole, self.peak_ppg_elgendi_mindelay)

        self.stacked_widget_peak.addWidget(self.page_peak_ppg_elgendi)
        self.page_peak_localmax = QWidget()
        self.page_peak_localmax.setObjectName(u"page_peak_localmax")
        self.formLayout_5 = QFormLayout(self.page_peak_localmax)
        self.formLayout_5.setObjectName(u"formLayout_5")
        self.label_15 = QLabel(self.page_peak_localmax)
        self.label_15.setObjectName(u"label_15")

        self.formLayout_5.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_15)

        self.peak_localmax_radius = DecimalSpinBox(self.page_peak_localmax)
        self.peak_localmax_radius.setObjectName(u"peak_localmax_radius")

        self.formLayout_5.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_localmax_radius)

        self.textBrowser = QTextBrowser(self.page_peak_localmax)
        self.textBrowser.setObjectName(u"textBrowser")
        self.textBrowser.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)

        self.formLayout_5.setWidget(1, QFormLayout.ItemRole.SpanningRole, self.textBrowser)

        self.stacked_widget_peak.addWidget(self.page_peak_localmax)
        self.page_peak_localmin = QWidget()
        self.page_peak_localmin.setObjectName(u"page_peak_localmin")
        self.formLayout_6 = QFormLayout(self.page_peak_localmin)
        self.formLayout_6.setObjectName(u"formLayout_6")
        self.label_17 = QLabel(self.page_peak_localmin)
        self.label_17.setObjectName(u"label_17")

        self.formLayout_6.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_17)

        self.peak_localmin_radius = DecimalSpinBox(self.page_peak_localmin)
        self.peak_localmin_radius.setObjectName(u"peak_localmin_radius")

        self.formLayout_6.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_localmin_radius)

        self.textBrowser_2 = QTextBrowser(self.page_peak_localmin)
        self.textBrowser_2.setObjectName(u"textBrowser_2")

        self.formLayout_6.setWidget(1, QFormLayout.ItemRole.SpanningRole, self.textBrowser_2)

        self.stacked_widget_peak.addWidget(self.page_peak_localmin)
        self.page_peak_xqrs = QWidget()
        self.page_peak_xqrs.setObjectName(u"page_peak_xqrs")
        self.formLayout_7 = QFormLayout(self.page_peak_xqrs)
        self.formLayout_7.setObjectName(u"formLayout_7")
        self.label_21 = QLabel(self.page_peak_xqrs)
        self.label_21.setObjectName(u"label_21")

        self.formLayout_7.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_21)

        self.peak_xqrs_direction = EnumComboBox(self.page_peak_xqrs)
        self.peak_xqrs_direction.setObjectName(u"peak_xqrs_direction")

        self.formLayout_7.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_xqrs_direction)

        self.label_19 = QLabel(self.page_peak_xqrs)
        self.label_19.setObjectName(u"label_19")

        self.formLayout_7.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_19)

        self.peak_xqrs_radius = DecimalSpinBox(self.page_peak_xqrs)
        self.peak_xqrs_radius.setObjectName(u"peak_xqrs_radius")

        self.formLayout_7.setWidget(1, QFormLayout.ItemRole.FieldRole, self.peak_xqrs_radius)

        self.label_20 = QLabel(self.page_peak_xqrs)
        self.label_20.setObjectName(u"label_20")

        self.formLayout_7.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_20)

        self.peak_xqrs_min_dist = DecimalSpinBox(self.page_peak_xqrs)
        self.peak_xqrs_min_dist.setObjectName(u"peak_xqrs_min_dist")

        self.formLayout_7.setWidget(2, QFormLayout.ItemRole.FieldRole, self.peak_xqrs_min_dist)

        self.stacked_widget_peak.addWidget(self.page_peak_xqrs)
        self.page_peak_ecg_nk = QWidget()
        self.page_peak_ecg_nk.setObjectName(u"page_peak_ecg_nk")
        self.formLayout_8 = QFormLayout(self.page_peak_ecg_nk)
        self.formLayout_8.setObjectName(u"formLayout_8")
        self.label_24 = QLabel(self.page_peak_ecg_nk)
        self.label_24.setObjectName(u"label_24")

        self.formLayout_8.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_24)

        self.peak_ecg_nk_smoothwindow = DecimalSpinBox(self.page_peak_ecg_nk)
        self.peak_ecg_nk_smoothwindow.setObjectName(u"peak_ecg_nk_smoothwindow")
        self.peak_ecg_nk_smoothwindow.setProperty(u"decimals", 0)
        self.peak_ecg_nk_smoothwindow.setProperty(u"f_minimum", 0.000000000000000)
        self.peak_ecg_nk_smoothwindow.setProperty(u"f_singleStep", 0.000000000000000)

        self.formLayout_8.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_ecg_nk_smoothwindow)

        self.label_25 = QLabel(self.page_peak_ecg_nk)
        self.label_25.setObjectName(u"label_25")

        self.formLayout_8.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_25)

        self.peak_ecg_nk_avgwindow = DecimalSpinBox(self.page_peak_ecg_nk)
        self.peak_ecg_nk_avgwindow.setObjectName(u"peak_ecg_nk_avgwindow")

        self.formLayout_8.setWidget(1, QFormLayout.ItemRole.FieldRole, self.peak_ecg_nk_avgwindow)

        self.label_22 = QLabel(self.page_peak_ecg_nk)
        self.label_22.setObjectName(u"label_22")

        self.formLayout_8.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_22)

        self.peak_ecg_nk_gradthreshweight = DecimalSpinBox(self.page_peak_ecg_nk)
        self.peak_ecg_nk_gradthreshweight.setObjectName(u"peak_ecg_nk_gradthreshweight")

        self.formLayout_8.setWidget(2, QFormLayout.ItemRole.FieldRole, self.peak_ecg_nk_gradthreshweight)

        self.label_23 = QLabel(self.page_peak_ecg_nk)
        self.label_23.setObjectName(u"label_23")

        self.formLayout_8.setWidget(3, QFormLayout.ItemRole.LabelRole, self.label_23)

        self.peak_ecg_nk_minlenweight = DecimalSpinBox(self.page_peak_ecg_nk)
        self.peak_ecg_nk_minlenweight.setObjectName(u"peak_ecg_nk_minlenweight")

        self.formLayout_8.setWidget(3, QFormLayout.ItemRole.FieldRole, self.peak_ecg_nk_minlenweight)

        self.label_26 = QLabel(self.page_peak_ecg_nk)
        self.label_26.setObjectName(u"label_26")

        self.formLayout_8.setWidget(4, QFormLayout.ItemRole.LabelRole, self.label_26)

        self.peak_ecg_nk_mindelay = DecimalSpinBox(self.page_peak_ecg_nk)
        self.peak_ecg_nk_mindelay.setObjectName(u"peak_ecg_nk_mindelay")

        self.formLayout_8.setWidget(4, QFormLayout.ItemRole.FieldRole, self.peak_ecg_nk_mindelay)

        self.stacked_widget_peak.addWidget(self.page_peak_ecg_nk)
        self.page_peak_ecg_gamboa = QWidget()
        self.page_peak_ecg_gamboa.setObjectName(u"page_peak_ecg_gamboa")
        self.formLayout_9 = QFormLayout(self.page_peak_ecg_gamboa)
        self.formLayout_9.setObjectName(u"formLayout_9")
        self.label_28 = QLabel(self.page_peak_ecg_gamboa)
        self.label_28.setObjectName(u"label_28")

        self.formLayout_9.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_28)

        self.peak_ecg_gamboa_tol = DecimalSpinBox(self.page_peak_ecg_gamboa)
        self.peak_ecg_gamboa_tol.setObjectName(u"peak_ecg_gamboa_tol")

        self.formLayout_9.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_ecg_gamboa_tol)

        self.stacked_widget_peak.addWidget(self.page_peak_ecg_gamboa)
        self.page_peak_ecg_emrich = QWidget()
        self.page_peak_ecg_emrich.setObjectName(u"page_peak_ecg_emrich")
        self.formLayout_10 = QFormLayout(self.page_peak_ecg_emrich)
        self.formLayout_10.setObjectName(u"formLayout_10")
        self.label_30 = QLabel(self.page_peak_ecg_emrich)
        self.label_30.setObjectName(u"label_30")

        self.formLayout_10.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_30)

        self.peak_ecg_emrich_window_overlap = DecimalSpinBox(self.page_peak_ecg_emrich)
        self.peak_ecg_emrich_window_overlap.setObjectName(u"peak_ecg_emrich_window_overlap")

        self.formLayout_10.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_ecg_emrich_window_overlap)

        self.label_27 = QLabel(self.page_peak_ecg_emrich)
        self.label_27.setObjectName(u"label_27")

        self.formLayout_10.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_27)

        self.peak_ecg_emrich_window_seconds = DecimalSpinBox(self.page_peak_ecg_emrich)
        self.peak_ecg_emrich_window_seconds.setObjectName(u"peak_ecg_emrich_window_seconds")

        self.formLayout_10.setWidget(1, QFormLayout.ItemRole.FieldRole, self.peak_ecg_emrich_window_seconds)

        self.peak_ecg_emrich_accelerated = QCheckBox(self.page_peak_ecg_emrich)
        self.peak_ecg_emrich_accelerated.setObjectName(u"peak_ecg_emrich_accelerated")

        self.formLayout_10.setWidget(2, QFormLayout.ItemRole.SpanningRole, self.peak_ecg_emrich_accelerated)

        self.stacked_widget_peak.addWidget(self.page_peak_ecg_emrich)
        self.page_peak_ecg_promac = QWidget()
        self.page_peak_ecg_promac.setObjectName(u"page_peak_ecg_promac")
        self.formLayout_11 = QFormLayout(self.page_peak_ecg_promac)
        self.formLayout_11.setObjectName(u"formLayout_11")
        self.label_31 = QLabel(self.page_peak_ecg_promac)
        self.label_31.setObjectName(u"label_31")

        self.formLayout_11.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_31)

        self.peak_ecg_promac_threshold = DecimalSpinBox(self.page_peak_ecg_promac)
        self.peak_ecg_promac_threshold.setObjectName(u"peak_ecg_promac_threshold")

        self.formLayout_11.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_ecg_promac_threshold)

        self.label_29 = QLabel(self.page_peak_ecg_promac)
        self.label_29.setObjectName(u"label_29")

        self.formLayout_11.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_29)

        self.peak_ecg_promac_gaussian_sd = DecimalSpinBox(self.page_peak_ecg_promac)
        self.peak_ecg_promac_gaussian_sd.setObjectName(u"peak_ecg_promac_gaussian_sd")

        self.formLayout_11.setWidget(1, QFormLayout.ItemRole.FieldRole, self.peak_ecg_promac_gaussian_sd)

        self.stacked_widget_peak.addWidget(self.page_peak_ecg_promac)
        self.page_peak_threshold = QWidget()
        self.page_peak_threshold.setObjectName(u"page_peak_threshold")
        self.formLayout_peak_threshold = QFormLayout(self.page_peak_threshold)
        self.formLayout_peak_threshold.setObjectName(u"formLayout_peak_threshold")
        self.label_peak_threshold_direction = QLabel(self.page_peak_threshold)
        self.label_peak_threshold_direction.setObjectName(u"label_peak_threshold_direction")

        self.formLayout_peak_threshold.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_peak_threshold_direction)

        self.peak_threshold_direction = EnumComboBox(self.page_peak_threshold)
        self.peak_threshold_direction.setObjectName(u"peak_threshold_direction")

        self.formLayout_peak_threshold.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_threshold_direction)

        self.label_peak_threshold_method = QLabel(self.page_peak_threshold)
        self.label_peak_threshold_method.setObjectName(u"label_peak_threshold_method")

        self.formLayout_peak_threshold.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_peak_threshold_method)

        self.peak_threshold_method = EnumComboBox(self.page_peak_threshold)
        self.peak_threshold_method.setObjectName(u"peak_threshold_method")

        self.formLayout_peak_threshold.setWidget(1, QFormLayout.ItemRole.FieldRole, self.peak_threshold_method)

        self.label_peak_threshold_value = QLabel(self.page_peak_threshold)
        self.label_peak_threshold_value.setObjectName(u"label_peak_threshold_value")

        self.formLayout_peak_threshold.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_peak_threshold_value)

        self.peak_threshold_value = DecimalSpinBox(self.page_peak_threshold)
        self.peak_threshold_value.setObjectName(u"peak_threshold_value")

        self.formLayout_peak_threshold.setWidget(2, QFormLayout.ItemRole.FieldRole, self.peak_threshold_value)

        self.label_peak_threshold_fixed_minimum = QLabel(self.page_peak_threshold)
        self.label_peak_threshold_fixed_minimum.setObjectName(u"label_peak_threshold_fixed_minimum")

        self.formLayout_peak_threshold.setWidget(3, QFormLayout.ItemRole.LabelRole, self.label_peak_threshold_fixed_minimum)

        self.peak_threshold_fixed_minimum = DecimalSpinBox(self.page_peak_threshold)
        self.peak_threshold_fixed_minimum.setObjectName(u"peak_threshold_fixed_minimum")

        self.formLayout_peak_threshold.setWidget(3, QFormLayout.ItemRole.FieldRole, self.peak_threshold_fixed_minimum)

        self.label_peak_threshold_reference_window = QLabel(self.page_peak_threshold)
        self.label_peak_threshold_reference_window.setObjectName(u"label_peak_threshold_reference_window")

        self.formLayout_peak_threshold.setWidget(4, QFormLayout.ItemRole.LabelRole, self.label_peak_threshold_reference_window)

        self.peak_threshold_reference_window = DecimalSpinBox(self.page_peak_threshold)
        self.peak_threshold_reference_window.setObjectName(u"peak_threshold_reference_window")

        self.formLayout_peak_threshold.setWidget(4, QFormLayout.ItemRole.FieldRole, self.peak_threshold_reference_window)

        self.label_peak_threshold_prominence_window = QLabel(self.page_peak_threshold)
        self.label_peak_threshold_prominence_window.setObjectName(u"label_peak_threshold_prominence_window")

        self.formLayout_peak_threshold.setWidget(5, QFormLayout.ItemRole.LabelRole, self.label_peak_threshold_prominence_window)

        self.peak_threshold_prominence_window = DecimalSpinBox(self.page_peak_threshold)
        self.peak_threshold_prominence_window.setObjectName(u"peak_threshold_prominence_window")

        self.formLayout_peak_threshold.setWidget(5, QFormLayout.ItemRole.FieldRole, self.peak_threshold_prominence_window)

        self.stacked_widget_peak.addWidget(self.page_peak_threshold)
        self.page_peak_slope = QWidget()
        self.page_peak_slope.setObjectName(u"page_peak_slope")
        self.formLayout_peak_slope = QFormLayout(self.page_peak_slope)
        self.formLayout_peak_slope.setObjectName(u"formLayout_peak_slope")
        self.label_peak_slope_direction = QLabel(self.page_peak_slope)
        self.label_peak_slope_direction.setObjectName(u"label_peak_slope_direction")

        self.formLayout_peak_slope.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_peak_slope_direction)

        self.peak_slope_direction = EnumComboBox(self.page_peak_slope)
        self.peak_slope_direction.setObjectName(u"peak_slope_direction")

        self.formLayout_peak_slope.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_slope_direction)

        self.label_peak_slope_max_rise_time = QLabel(self.page_peak_slope)
        self.label_peak_slope_max_rise_time.setObjectName(u"label_peak_slope_max_rise_time")

        self.formLayout_peak_slope.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_peak_slope_max_rise_time)

        self.peak_slope_max_rise_time = DecimalSpinBox(self.page_peak_slope)
        self.peak_slope_max_rise_time.setObjectName(u"peak_slope_max_rise_time")

        self.formLayout_peak_slope.setWidget(1, QFormLayout.ItemRole.FieldRole, self.peak_slope_max_rise_time)

        self.label_peak_slope_rise_method = QLabel(self.page_peak_slope)
        self.label_peak_slope_rise_method.setObjectName(u"label_peak_slope_rise_method")

        self.formLayout_peak_slope.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_peak_slope_rise_method)

        self.peak_slope_rise_method = EnumComboBox(self.page_peak_slope)
        self.peak_slope_rise_method.setObjectName(u"peak_slope_rise_method")

        self.formLayout_peak_slope.setWidget(2, QFormLayout.ItemRole.FieldRole, self.peak_slope_rise_method)

        self.label_peak_slope_rise_value = QLabel(self.page_peak_slope)
        self.label_peak_slope_rise_value.setObjectName(u"label_peak_slope_rise_value")

        self.formLayout_peak_slope.setWidget(3, QFormLayout.ItemRole.LabelRole, self.label_peak_slope_rise_value)

        self.peak_slope_rise_value = DecimalSpinBox(self.page_peak_slope)
        self.peak_slope_rise_value.setObjectName(u"peak_slope_rise_value")

        self.formLayout_peak_slope.setWidget(3, QFormLayout.ItemRole.FieldRole, self.peak_slope_rise_value)

        self.label_peak_slope_rise_fixed = QLabel(self.page_peak_slope)
        self.label_peak_slope_rise_fixed.setObjectName(u"label_peak_slope_rise_fixed")

        self.formLayout_peak_slope.setWidget(4, QFormLayout.ItemRole.LabelRole, self.label_peak_slope_rise_fixed)

        self.peak_slope_rise_fixed = DecimalSpinBox(self.page_peak_slope)
        self.peak_slope_rise_fixed.setObjectName(u"peak_slope_rise_fixed")

        self.formLayout_peak_slope.setWidget(4, QFormLayout.ItemRole.FieldRole, self.peak_slope_rise_fixed)

        self.label_peak_slope_rise_window = QLabel(self.page_peak_slope)
        self.label_peak_slope_rise_window.setObjectName(u"label_peak_slope_rise_window")

        self.formLayout_peak_slope.setWidget(5, QFormLayout.ItemRole.LabelRole, self.label_peak_slope_rise_window)

        self.peak_slope_rise_window = DecimalSpinBox(self.page_peak_slope)
        self.peak_slope_rise_window.setObjectName(u"peak_slope_rise_window")

        self.formLayout_peak_slope.setWidget(5, QFormLayout.ItemRole.FieldRole, self.peak_slope_rise_window)

        self.label_peak_slope_min_slope = QLabel(self.page_peak_slope)
        self.label_peak_slope_min_slope.setObjectName(u"label_peak_slope_min_slope")

        self.formLayout_peak_slope.setWidget(6, QFormLayout.ItemRole.LabelRole, self.label_peak_slope_min_slope)

        self.peak_slope_min_slope = DecimalSpinBox(self.page_peak_slope)
        self.peak_slope_min_slope.setObjectName(u"peak_slope_min_slope")

        self.formLayout_peak_slope.setWidget(6, QFormLayout.ItemRole.FieldRole, self.peak_slope_min_slope)

        self.label_peak_slope_pair_distance = QLabel(self.page_peak_slope)
        self.label_peak_slope_pair_distance.setObjectName(u"label_peak_slope_pair_distance")

        self.formLayout_peak_slope.setWidget(7, QFormLayout.ItemRole.LabelRole, self.label_peak_slope_pair_distance)

        self.peak_slope_pair_distance = DecimalSpinBox(self.page_peak_slope)
        self.peak_slope_pair_distance.setObjectName(u"peak_slope_pair_distance")

        self.formLayout_peak_slope.setWidget(7, QFormLayout.ItemRole.FieldRole, self.peak_slope_pair_distance)

        self.label_peak_slope_pair_ratio = QLabel(self.page_peak_slope)
        self.label_peak_slope_pair_ratio.setObjectName(u"label_peak_slope_pair_ratio")

        self.formLayout_peak_slope.setWidget(8, QFormLayout.ItemRole.LabelRole, self.label_peak_slope_pair_ratio)

        self.peak_slope_pair_ratio = DecimalSpinBox(self.page_peak_slope)
        self.peak_slope_pair_ratio.setObjectName(u"peak_slope_pair_ratio")

        self.formLayout_peak_slope.setWidget(8, QFormLayout.ItemRole.FieldRole, self.peak_slope_pair_ratio)

        self.stacked_widget_peak.addWidget(self.page_peak_slope)
        self.page_peak_merge = QWidget()
        self.page_peak_merge.setObjectName(u"page_peak_merge")
        self.formLayout_peak_merge = QFormLayout(self.page_peak_merge)
        self.formLayout_peak_merge.setObjectName(u"formLayout_peak_merge")
        self.label_peak_merge_min_distance = QLabel(self.page_peak_merge)
        self.label_peak_merge_min_distance.setObjectName(u"label_peak_merge_min_distance")

        self.formLayout_peak_merge.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_peak_merge_min_distance)

        self.peak_merge_min_distance = DecimalSpinBox(self.page_peak_merge)
        self.peak_merge_min_distance.setObjectName(u"peak_merge_min_distance")

        self.formLayout_peak_merge.setWidget(0, QFormLayout.ItemRole.FieldRole, self.peak_merge_min_distance)

        self.stacked_widget_peak.addWidget(self.page_peak_merge)
        self.page_peak_no_params = QWidget()
        self.page_peak_no_params.setObjectName(u"page_peak_no_params")
        self.verticalLayout_2 = QVBoxLayout(self.page_peak_no_params)
        self.verticalLayout_2.setObjectName(u"verticalLayout_2")
        self.label_32 = QLabel(self.page_peak_no_params)
        self.label_32.setObjectName(u"label_32")
        self.label_32.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label_32.setWordWrap(True)

        self.verticalLayout_2.addWidget(self.label_32)

        self.stacked_widget_peak.addWidget(self.page_peak_no_params)

        self.verticalLayout_3.addWidget(self.stacked_widget_peak)


        self.gridLayout_2.addWidget(self.groupBox_2, 0, 1, 1, 1)

        self.tab_widget_params.addTab(self.tab_peak, "")
        self.tab_double_beats = QWidget()
        self.tab_double_beats.setObjectName(u"tab_double_beats")
        self.verticalLayout_double_beats = QVBoxLayout(self.tab_double_beats)
        self.verticalLayout_double_beats.setObjectName(u"verticalLayout_double_beats")
        self.db_enabled = QCheckBox(self.tab_double_beats)
        self.db_enabled.setObjectName(u"db_enabled")

        self.verticalLayout_double_beats.addWidget(self.db_enabled)

        self.db_group = QGroupBox(self.tab_double_beats)
        self.db_group.setObjectName(u"db_group")
        self.formLayout_double_beats = QFormLayout(self.db_group)
        self.formLayout_double_beats.setObjectName(u"formLayout_double_beats")
        self.label_db_window_length = QLabel(self.db_group)
        self.label_db_window_length.setObjectName(u"label_db_window_length")

        self.formLayout_double_beats.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_db_window_length)

        self.db_window_length = DecimalSpinBox(self.db_group)
        self.db_window_length.setObjectName(u"db_window_length")

        self.formLayout_double_beats.setWidget(0, QFormLayout.ItemRole.FieldRole, self.db_window_length)

        self.label_db_height_difference = QLabel(self.db_group)
        self.label_db_height_difference.setObjectName(u"label_db_height_difference")

        self.formLayout_double_beats.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_db_height_difference)

        self.db_height_difference = DecimalSpinBox(self.db_group)
        self.db_height_difference.setObjectName(u"db_height_difference")

        self.formLayout_double_beats.setWidget(1, QFormLayout.ItemRole.FieldRole, self.db_height_difference)

        self.label_db_spacing_difference = QLabel(self.db_group)
        self.label_db_spacing_difference.setObjectName(u"label_db_spacing_difference")

        self.formLayout_double_beats.setWidget(2, QFormLayout.ItemRole.LabelRole, self.label_db_spacing_difference)

        self.db_spacing_difference = DecimalSpinBox(self.db_group)
        self.db_spacing_difference.setObjectName(u"db_spacing_difference")

        self.formLayout_double_beats.setWidget(2, QFormLayout.ItemRole.FieldRole, self.db_spacing_difference)

        self.label_db_irregularity = QLabel(self.db_group)
        self.label_db_irregularity.setObjectName(u"label_db_irregularity")

        self.formLayout_double_beats.setWidget(3, QFormLayout.ItemRole.LabelRole, self.label_db_irregularity)

        self.db_irregularity = DecimalSpinBox(self.db_group)
        self.db_irregularity.setObjectName(u"db_irregularity")

        self.formLayout_double_beats.setWidget(3, QFormLayout.ItemRole.FieldRole, self.db_irregularity)

        self.label_db_rate_factor = QLabel(self.db_group)
        self.label_db_rate_factor.setObjectName(u"label_db_rate_factor")

        self.formLayout_double_beats.setWidget(4, QFormLayout.ItemRole.LabelRole, self.label_db_rate_factor)

        self.db_rate_factor = DecimalSpinBox(self.db_group)
        self.db_rate_factor.setObjectName(u"db_rate_factor")

        self.formLayout_double_beats.setWidget(4, QFormLayout.ItemRole.FieldRole, self.db_rate_factor)

        self.label_db_neighbourhood = QLabel(self.db_group)
        self.label_db_neighbourhood.setObjectName(u"label_db_neighbourhood")

        self.formLayout_double_beats.setWidget(5, QFormLayout.ItemRole.LabelRole, self.label_db_neighbourhood)

        self.db_neighbourhood = DecimalSpinBox(self.db_group)
        self.db_neighbourhood.setObjectName(u"db_neighbourhood")

        self.formLayout_double_beats.setWidget(5, QFormLayout.ItemRole.FieldRole, self.db_neighbourhood)


        self.verticalLayout_double_beats.addWidget(self.db_group)

        self.db_legend = QLabel(self.tab_double_beats)
        self.db_legend.setObjectName(u"db_legend")
        self.db_legend.setTextFormat(Qt.TextFormat.RichText)
        self.db_legend.setWordWrap(True)

        self.verticalLayout_double_beats.addWidget(self.db_legend)

        self.verticalSpacer_double_beats = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.verticalLayout_double_beats.addItem(self.verticalSpacer_double_beats)

        self.tab_widget_params.addTab(self.tab_double_beats, "")
        self.tab_rate = QWidget()
        self.tab_rate.setObjectName(u"tab_rate")
        self.gridLayout_4 = QGridLayout(self.tab_rate)
        self.gridLayout_4.setObjectName(u"gridLayout_4")
        self.label_rate_method = QLabel(self.tab_rate)
        self.label_rate_method.setObjectName(u"label_rate_method")

        self.gridLayout_4.addWidget(self.label_rate_method, 0, 0, 1, 1)

        self.rate_method = EnumComboBox(self.tab_rate)
        self.rate_method.setObjectName(u"rate_method")

        self.gridLayout_4.addWidget(self.rate_method, 0, 1, 1, 1)

        self.label_35 = QLabel(self.tab_rate)
        self.label_35.setObjectName(u"label_35")

        self.gridLayout_4.addWidget(self.label_35, 1, 0, 1, 1)

        self.rate_handle_incomplete = EnumComboBox(self.tab_rate)
        self.rate_handle_incomplete.setObjectName(u"rate_handle_incomplete")

        self.gridLayout_4.addWidget(self.rate_handle_incomplete, 1, 1, 1, 1)

        self.groupBox = QGroupBox(self.tab_rate)
        self.groupBox.setObjectName(u"groupBox")
        self.formLayout_4 = QFormLayout(self.groupBox)
        self.formLayout_4.setObjectName(u"formLayout_4")
        self.label_34 = QLabel(self.groupBox)
        self.label_34.setObjectName(u"label_34")

        self.formLayout_4.setWidget(0, QFormLayout.ItemRole.LabelRole, self.label_34)

        self.rate_every = DecimalSpinBox(self.groupBox)
        self.rate_every.setObjectName(u"rate_every")

        self.formLayout_4.setWidget(0, QFormLayout.ItemRole.FieldRole, self.rate_every)

        self.label_33 = QLabel(self.groupBox)
        self.label_33.setObjectName(u"label_33")

        self.formLayout_4.setWidget(1, QFormLayout.ItemRole.LabelRole, self.label_33)

        self.rate_period = DecimalSpinBox(self.groupBox)
        self.rate_period.setObjectName(u"rate_period")

        self.formLayout_4.setWidget(1, QFormLayout.ItemRole.FieldRole, self.rate_period)


        self.gridLayout_4.addWidget(self.groupBox, 2, 0, 1, 2)

        self.verticalSpacer_rate = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.gridLayout_4.addItem(self.verticalSpacer_rate, 3, 0, 1, 1)

        self.tab_widget_params.addTab(self.tab_rate, "")

        self.gridLayout_3.addWidget(self.tab_widget_params, 1, 0, 1, 1)

        self.buttonBox = QDialogButtonBox(paramDialog)
        self.buttonBox.setObjectName(u"buttonBox")
        self.buttonBox.setOrientation(Qt.Orientation.Horizontal)
        self.buttonBox.setStandardButtons(QDialogButtonBox.StandardButton.Cancel|QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.RestoreDefaults)

        self.gridLayout_3.addWidget(self.buttonBox, 2, 0, 1, 1)


        self.retranslateUi(paramDialog)
        self.buttonBox.accepted.connect(paramDialog.accept)
        self.buttonBox.rejected.connect(paramDialog.reject)

        self.tab_widget_params.setCurrentIndex(0)
        self.stacked_widget_peak.setCurrentIndex(0)


        QMetaObject.connectSlotsByName(paramDialog)
    # setupUi

    def retranslateUi(self, paramDialog):
        paramDialog.setWindowTitle(QCoreApplication.translate("paramDialog", u"Processing Configuration", None))
        self.label_config_name.setText(QCoreApplication.translate("paramDialog", u"Name", None))
        self.label_config_description.setText(QCoreApplication.translate("paramDialog", u"Description", None))
        self.config_template_note.setText(QCoreApplication.translate("paramDialog", u"Built-in template. A changed template is saved as a new configuration under a name you choose.", None))
        self.sf_steps_groupBox.setTitle(QCoreApplication.translate("paramDialog", u"Filter Steps", None))
        self.sf_add_step.setText(QCoreApplication.translate("paramDialog", u"Add", None))
        self.sf_remove_step.setText(QCoreApplication.translate("paramDialog", u"Remove", None))
        self.sf_move_up.setText(QCoreApplication.translate("paramDialog", u"Move Up", None))
        self.sf_move_down.setText(QCoreApplication.translate("paramDialog", u"Move Down", None))
        self.sf_groupBox.setTitle(QCoreApplication.translate("paramDialog", u"Selected Step", None))
        self.label.setText(QCoreApplication.translate("paramDialog", u"Method", None))
        self.label_3.setText(QCoreApplication.translate("paramDialog", u"Lower cutoff", None))
        self.label_4.setText(QCoreApplication.translate("paramDialog", u"Upper cutoff", None))
        self.label_5.setText(QCoreApplication.translate("paramDialog", u"Order", None))
        self.label_6.setText(QCoreApplication.translate("paramDialog", u"Window Size", None))
        self.label_7.setText(QCoreApplication.translate("paramDialog", u"Powerline", None))
        self.std_groupBox.setTitle(QCoreApplication.translate("paramDialog", u"Standardization Parameters", None))
        self.label_10.setText(QCoreApplication.translate("paramDialog", u"Rolling Window", None))
        self.std_rolling_window.setText("")
        self.label_9.setText(QCoreApplication.translate("paramDialog", u"Window Size", None))
        self.label_2.setText(QCoreApplication.translate("paramDialog", u"Method", None))
        self.tab_widget_params.setTabText(self.tab_widget_params.indexOf(self.tab_processing), QCoreApplication.translate("paramDialog", u"Preprocessing", None))
        self.peak_steps_groupBox.setTitle(QCoreApplication.translate("paramDialog", u"Detection Steps", None))
        self.peak_add_step.setText(QCoreApplication.translate("paramDialog", u"Add", None))
        self.peak_remove_step.setText(QCoreApplication.translate("paramDialog", u"Remove", None))
        self.peak_move_up.setText(QCoreApplication.translate("paramDialog", u"Move Up", None))
        self.peak_move_down.setText(QCoreApplication.translate("paramDialog", u"Move Down", None))
        self.groupBox_2.setTitle(QCoreApplication.translate("paramDialog", u"Selected Step", None))
        self.detectionMethodLabel.setText(QCoreApplication.translate("paramDialog", u"Method", None))
        self.label_11.setText(QCoreApplication.translate("paramDialog", u"Peak Window", None))
        self.label_12.setText(QCoreApplication.translate("paramDialog", u"Beat Window", None))
        self.label_13.setText(QCoreApplication.translate("paramDialog", u"Beat Offset", None))
        self.label_14.setText(QCoreApplication.translate("paramDialog", u"Minimum Delay", None))
        self.label_15.setText(QCoreApplication.translate("paramDialog", u"Radius", None))
        self.textBrowser.setMarkdown(QCoreApplication.translate("paramDialog", u"Defaults to **half the sampling rate** of the signal. If this doesn't produce\n"
"good results, try out  different values **between a quarter and triple**  the\n"
"sampling rate, or **using a different preprocessing pipeline** (sometimes **not\n"
"preprocessing** actually  produces better peak detection results, so try that  as\n"
"well)\n"
"\n"
"", None))
        self.textBrowser.setHtml(QCoreApplication.translate("paramDialog", u"<!DOCTYPE HTML PUBLIC \"-//W3C//DTD HTML 4.0//EN\" \"http://www.w3.org/TR/REC-html40/strict.dtd\">\n"
"<html><head><meta name=\"qrichtext\" content=\"1\" /><meta charset=\"utf-8\" /><style type=\"text/css\">\n"
"p, li { white-space: pre-wrap; }\n"
"hr { height: 1px; border-width: 0; }\n"
"li.unchecked::marker { content: \"\\2610\"; }\n"
"li.checked::marker { content: \"\\2612\"; }\n"
"</style></head><body style=\" font-family:'Segoe UI'; font-size:9pt; font-weight:400; font-style:normal;\">\n"
"<p style=\" margin-top:6px; margin-bottom:6px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px;\">Defaults to <span style=\" font-weight:700;\">half the sampling rate</span> of the signal. If this doesn't produce good results, try out  different values <span style=\" font-weight:700;\">between a quarter and triple</span>  the sampling rate, or <span style=\" font-weight:700;\">using a different preprocessing pipeline</span> (sometimes <span style=\" font-weight:700;\">not preprocessing</span> actu"
                        "ally  produces better peak detection results, so try that  as well)</p></body></html>", None))
        self.label_17.setText(QCoreApplication.translate("paramDialog", u"Radius", None))
        self.textBrowser_2.setHtml(QCoreApplication.translate("paramDialog", u"<!DOCTYPE HTML PUBLIC \"-//W3C//DTD HTML 4.0//EN\" \"http://www.w3.org/TR/REC-html40/strict.dtd\">\n"
"<html><head><meta name=\"qrichtext\" content=\"1\" /><meta charset=\"utf-8\" /><style type=\"text/css\">\n"
"p, li { white-space: pre-wrap; }\n"
"hr { height: 1px; border-width: 0; }\n"
"li.unchecked::marker { content: \"\\2610\"; }\n"
"li.checked::marker { content: \"\\2612\"; }\n"
"</style></head><body style=\" font-family:'Segoe UI'; font-size:9pt; font-weight:400; font-style:normal;\">\n"
"<p style=\" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px;\">Defaults to <span style=\" font-weight:700;\">half the sampling rate</span> of the signal. If this doesn't produce good results, try out  different values <span style=\" font-weight:700;\">between a quarter and triple</span>  the sampling rate, or <span style=\" font-weight:700;\">using a different preprocessing pipeline</span> (sometimes <span style=\" font-weight:700;\">not preprocessing</span> actu"
                        "ally  produces better peak detection results, so try that  as well)</p></body></html>", None))
        self.label_21.setText(QCoreApplication.translate("paramDialog", u"Peak Adjustment", None))
        self.label_19.setText(QCoreApplication.translate("paramDialog", u"Radius", None))
        self.label_20.setText(QCoreApplication.translate("paramDialog", u"Min. Distance", None))
        self.label_24.setText(QCoreApplication.translate("paramDialog", u"Smooth Window", None))
        self.label_25.setText(QCoreApplication.translate("paramDialog", u"Average Window", None))
        self.label_22.setText(QCoreApplication.translate("paramDialog", u"Grad. Thresh. Weight", None))
        self.label_23.setText(QCoreApplication.translate("paramDialog", u"Min. Length Weight", None))
        self.label_26.setText(QCoreApplication.translate("paramDialog", u"Minimum Delay", None))
        self.label_28.setText(QCoreApplication.translate("paramDialog", u"Tolerance", None))
        self.label_30.setText(QCoreApplication.translate("paramDialog", u"Window Overlap", None))
        self.label_27.setText(QCoreApplication.translate("paramDialog", u"Window Seconds", None))
        self.peak_ecg_emrich_accelerated.setText(QCoreApplication.translate("paramDialog", u"Accelerated", None))
        self.label_31.setText(QCoreApplication.translate("paramDialog", u"Threshold", None))
        self.label_29.setText(QCoreApplication.translate("paramDialog", u"Gaussian SD", None))
        self.label_peak_threshold_direction.setText(QCoreApplication.translate("paramDialog", u"Direction", None))
        self.label_peak_threshold_method.setText(QCoreApplication.translate("paramDialog", u"Threshold", None))
        self.label_peak_threshold_value.setText(QCoreApplication.translate("paramDialog", u"Threshold Value", None))
        self.label_peak_threshold_fixed_minimum.setText(QCoreApplication.translate("paramDialog", u"Fixed Minimum", None))
        self.label_peak_threshold_reference_window.setText(QCoreApplication.translate("paramDialog", u"Reference Window", None))
        self.label_peak_threshold_prominence_window.setText(QCoreApplication.translate("paramDialog", u"Prominence Window", None))
        self.label_peak_slope_direction.setText(QCoreApplication.translate("paramDialog", u"Direction", None))
        self.label_peak_slope_max_rise_time.setText(QCoreApplication.translate("paramDialog", u"Max. Rise Time", None))
        self.label_peak_slope_rise_method.setText(QCoreApplication.translate("paramDialog", u"Minimum Rise", None))
        self.label_peak_slope_rise_value.setText(QCoreApplication.translate("paramDialog", u"Rise Value", None))
        self.label_peak_slope_rise_fixed.setText(QCoreApplication.translate("paramDialog", u"Fixed Minimum", None))
        self.label_peak_slope_rise_window.setText(QCoreApplication.translate("paramDialog", u"Reference Window", None))
        self.label_peak_slope_min_slope.setText(QCoreApplication.translate("paramDialog", u"Minimum Slope", None))
        self.label_peak_slope_pair_distance.setText(QCoreApplication.translate("paramDialog", u"Pair Distance", None))
        self.label_peak_slope_pair_ratio.setText(QCoreApplication.translate("paramDialog", u"Pair Ratio", None))
        self.label_peak_merge_min_distance.setText(QCoreApplication.translate("paramDialog", u"Min. Distance", None))
        self.label_32.setText(QCoreApplication.translate("paramDialog", u"Selected method doesn't have any adjustable parameters.", None))
        self.tab_widget_params.setTabText(self.tab_widget_params.indexOf(self.tab_peak), QCoreApplication.translate("paramDialog", u"Peak detection", None))
        self.db_enabled.setText(QCoreApplication.translate("paramDialog", u"Check the peaks for double beats", None))
        self.db_group.setTitle(QCoreApplication.translate("paramDialog", u"Windows and thresholds", None))
        self.label_db_window_length.setText(QCoreApplication.translate("paramDialog", u"Window length", None))
        self.label_db_height_difference.setText(QCoreApplication.translate("paramDialog", u"Height difference", None))
        self.label_db_spacing_difference.setText(QCoreApplication.translate("paramDialog", u"Spacing difference", None))
        self.label_db_irregularity.setText(QCoreApplication.translate("paramDialog", u"Irregularity", None))
        self.label_db_rate_factor.setText(QCoreApplication.translate("paramDialog", u"Rate factor", None))
        self.label_db_neighbourhood.setText(QCoreApplication.translate("paramDialog", u"Neighbourhood", None))
        self.db_legend.setText(QCoreApplication.translate("paramDialog", u"<html><head/><body><p>Strips along the bottom of the plots, from the top:<br/><span style=\" color:#d3d3d3;\">\u25a0</span> elevated rate<br/><span style=\" color:#ff1493;\">\u25a0</span> irregular spacing<br/><span style=\" color:#00fa9a;\">\u25a0</span> spacing pattern<br/><span style=\" color:#ff8c00;\">\u25a0</span> height steps</p><p>The check marks stretches of the recording. It never changes a peak.</p></body></html>", None))
        self.tab_widget_params.setTabText(self.tab_widget_params.indexOf(self.tab_double_beats), QCoreApplication.translate("paramDialog", u"Double beats", None))
        self.label_rate_method.setText(QCoreApplication.translate("paramDialog", u"Rate method", None))
        self.label_35.setText(QCoreApplication.translate("paramDialog", u"Incomplete window handling method", None))
        self.groupBox.setTitle(QCoreApplication.translate("paramDialog", u"Rolling window", None))
        self.label_34.setText(QCoreApplication.translate("paramDialog", u"New window every", None))
        self.label_33.setText(QCoreApplication.translate("paramDialog", u"Window Length", None))
        self.tab_widget_params.setTabText(self.tab_widget_params.indexOf(self.tab_rate), QCoreApplication.translate("paramDialog", u"Rate calculation", None))
    # retranslateUi

