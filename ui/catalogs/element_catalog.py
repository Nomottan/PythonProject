"""
Реестр типов элементов.

Содержит:
    ElementType — тип элемента.
    ElementMark — метки возможностей элемента.
    ElementDescriptor — тип + метки.
    ElementCatalog — реестр классов и экземпляров.

Роль в программе:
    Сложные композитные элементы запрашивают у каталога тип и
    метки дочерних элементов и сами выбирают поведение.
    Каталог не хранит поведение и не применяет стили.
"""

from dataclasses import dataclass, field
from enum import Enum, auto

class ElementType(Enum):
    """Тип элемента."""

    TABLE = auto()
    HEADER = auto()
    LABEL = auto()
    INPUT = auto()
    BUTTON = auto()
    DROPDOWN = auto()
    CHECKBOX = auto()
    UNKNOWN = auto()

class ElementMark(Enum):
    """Метка возможностей элемента."""

    INTERACTIVE = auto()
    COMPOSITE = auto()
    EMITS_SIGNALS = auto()
    EDITABLE = auto()
    FOCUSABLE = auto()

@dataclass(frozen=True)
class ElementDescriptor:
    """Описание элемента.

    Поля:
        element_type — тип элемента.
        marks — неизменяемый набор меток.
    """

    element_type: ElementType = ElementType.UNKNOWN
    marks: frozenset[ElementMark] = field(
        default_factory=frozenset,
    )

UNKNOWN_DESCRIPTOR = ElementDescriptor(
    element_type=ElementType.UNKNOWN,
    marks=frozenset(),
)

class ElementCatalog:
    """Реестр типов элементов.

    Публичный API:
        register — регистрирует класс.
        get_descriptor_for_class — ищет по классу.
        get_descriptor_for_widget — ищет по экземпляру.

    Поиск:
        сначала точное совпадение класса, затем MRO,
        затем UNKNOWN.
    """

    def __init__(self, logger=None):
        """Конструктор.

        Вход:
            logger — LoggerV2 или None. При None неизвестный
                     класс не логируется.
        """
        self._logger = logger
        self._registry: dict[type, ElementDescriptor] = {}

    def register(self, widget_class: type,
                 element_type: ElementType,
                 marks=None) -> ElementDescriptor:
        """Регистрирует класс элемента.

        Вход:
            widget_class — класс виджета.
            element_type — ElementType.
            marks — итератор ElementMark или None.

        Выход:
            Зарегистрированный ElementDescriptor.
        """
        descriptor = ElementDescriptor(
            element_type=element_type,
            marks=frozenset(marks or ()),
        )
        self._registry[widget_class] = descriptor
        return descriptor

    def get_descriptor_for_class(self, widget_class: type) -> ElementDescriptor:
        """Возвращает описание по классу.

        Вход:
            widget_class — класс виджета.

        Выход:
            ElementDescriptor. UNKNOWN, если класс не найден.

        Роль:
            Сначала точное совпадение, затем MRO. Это позволяет
            подклассам наследовать тип родителя без отдельной
            регистрации.
        """
        if widget_class is None:
            return UNKNOWN_DESCRIPTOR

        if not isinstance(widget_class, type):
            return UNKNOWN_DESCRIPTOR

        descriptor = self._registry.get(widget_class)
        if descriptor is not None:
            return descriptor

        for base in getattr(widget_class, "__mro__", ())[1:]:
            descriptor = self._registry.get(base)
            if descriptor is not None:
                return descriptor

        if self._logger is not None:
            name = getattr(widget_class, "__name__", str(widget_class))
            self._logger.debug(
                f"ElementCatalog: неизвестный класс {name}"
            )
        return UNKNOWN_DESCRIPTOR

    def get_descriptor_for_widget(self, widget) -> ElementDescriptor:
        """Возвращает описание по экземпляру.

        Вход:
            widget — QWidget или любой объект.

        Выход:
            ElementDescriptor. UNKNOWN, если тип не найден.
        """
        if widget is None:
            return UNKNOWN_DESCRIPTOR

        try:
            widget_class = type(widget)
        except TypeError:
            return UNKNOWN_DESCRIPTOR

        return self.get_descriptor_for_class(widget_class)