# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'param_inputs_new.ui'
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
from PySide6.QtWidgets import (QApplication, QComboBox, QHBoxLayout, QLabel,
    QSizePolicy, QSpacerItem, QToolButton, QVBoxLayout,
    QWidget)

from pyside_widgets import CommandBar
from . import rc_resources

class Ui_processingInputs(object):
    def setupUi(self, processingInputs):
        if not processingInputs.objectName():
            processingInputs.setObjectName(u"processingInputs")
        processingInputs.resize(280, 76)
        self.verticalLayout = QVBoxLayout(processingInputs)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.cb_processing = CommandBar(processingInputs)
        self.cb_processing.setObjectName(u"cb_processing")
        self.cb_processing.setProperty(u"fill", True)
        self.cb_processing.setProperty(u"alignment", Qt.AlignmentFlag.AlignLeading)

        self.verticalLayout.addWidget(self.cb_processing)

        self.horizontalLayout = QHBoxLayout()
        self.horizontalLayout.setObjectName(u"horizontalLayout")
        self.label_configuration = QLabel(processingInputs)
        self.label_configuration.setObjectName(u"label_configuration")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.label_configuration.sizePolicy().hasHeightForWidth())
        self.label_configuration.setSizePolicy(sizePolicy)
        self.label_configuration.setMinimumSize(QSize(0, 24))

        self.horizontalLayout.addWidget(self.label_configuration)

        self.combo_configuration = QComboBox(processingInputs)
        self.combo_configuration.setObjectName(u"combo_configuration")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(0)
        sizePolicy1.setHeightForWidth(self.combo_configuration.sizePolicy().hasHeightForWidth())
        self.combo_configuration.setSizePolicy(sizePolicy1)
        self.combo_configuration.setMinimumContentsLength(12)
        self.combo_configuration.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)

        self.horizontalLayout.addWidget(self.combo_configuration)

        self.btn_edit_configuration = QToolButton(processingInputs)
        self.btn_edit_configuration.setObjectName(u"btn_edit_configuration")
        icon = QIcon()
        iconThemeName = u"EditSettings"
        if QIcon.hasThemeIcon(iconThemeName):
            icon = QIcon.fromTheme(iconThemeName)
        else:
            icon.addFile(u":/icons/EditSettings.svg", QSize(), QIcon.Mode.Normal, QIcon.State.Off)

        self.btn_edit_configuration.setIcon(icon)

        self.horizontalLayout.addWidget(self.btn_edit_configuration)

        self.btn_manage_configurations = QToolButton(processingInputs)
        self.btn_manage_configurations.setObjectName(u"btn_manage_configurations")
        icon1 = QIcon()
        iconThemeName = u"MoreHorizontal"
        if QIcon.hasThemeIcon(iconThemeName):
            icon1 = QIcon.fromTheme(iconThemeName)
        else:
            icon1.addFile(u":/icons/MoreHorizontal.svg", QSize(), QIcon.Mode.Normal, QIcon.State.Off)

        self.btn_manage_configurations.setIcon(icon1)
        self.btn_manage_configurations.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        self.horizontalLayout.addWidget(self.btn_manage_configurations)


        self.verticalLayout.addLayout(self.horizontalLayout)

        self.verticalSpacer = QSpacerItem(20, 40, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)

        self.verticalLayout.addItem(self.verticalSpacer)


        self.retranslateUi(processingInputs)

        QMetaObject.connectSlotsByName(processingInputs)
    # setupUi

    def retranslateUi(self, processingInputs):
        processingInputs.setWindowTitle(QCoreApplication.translate("processingInputs", u"Form", None))
        self.label_configuration.setText(QCoreApplication.translate("processingInputs", u"Configuration", None))
        self.btn_edit_configuration.setText(QCoreApplication.translate("processingInputs", u"Edit", None))
        self.btn_manage_configurations.setText(QCoreApplication.translate("processingInputs", u"More", None))
    # retranslateUi

