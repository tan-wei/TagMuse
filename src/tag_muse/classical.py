from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from types import MappingProxyType
from typing import Any

from tag_muse.metadata import DEFAULT_MAPPINGS, FormatMapping
from tag_muse.rules.annotations import strip_annotations
from tag_muse.rules.base import ParseError as ParseError
from tag_muse.rules.family import classify_family, extract_work_number, work_type_name
from tag_muse.scoring import (
    PartKind,
    PerformerKind,
    ScoringError,
    ScoringPart,
    parse_instrumentation,
)

_IDENTITY_PARENS = re.compile(r"(.+) \((.*)\)")
_MEDIUM_PATTERN = re.compile(r"(.+?) (?:Works|Music|Pieces)", re.IGNORECASE)
_GROUPING_INSTRUMENT = re.compile(r"\s*[^()]+\(([^()]+)\)\s*")
_HAS_DIGIT = re.compile(r"[0-9]")
_KEY_PATTERN = re.compile(r"(.*) in ([A-G](?:-flat|-sharp)? (?:Major|Minor))(?: '([^']+)')?")
_QUOTED_PATTERN = re.compile(r"(.*) '([^']+)'")
_GROUP_PATTERN = re.compile(r"([^()]+) \((.+)\)")


@dataclass(frozen=True)
class Person:
    identity: str
    family: str
    given_names: tuple[str, ...]


def _initials(given_names: Sequence[str]) -> tuple[str, ...]:
    """Initials for each hyphen-separated part of every given name.

    ``Jean-Marie`` contributes both ``J`` and ``M``: a hyphenated given name is
    two names, not one.
    """
    initials: list[str] = []
    for name in given_names:
        initials.extend(part[0] for part in name.split("-") if part)
    return tuple(initials)


def abbreviate_person(person: Person) -> str:
    initials = "".join(_initials(person.given_names))
    return person.family + (" " + initials if initials else "")


def person_prefix(person: Person, distinguish: bool) -> str:
    if distinguish and person.given_names:
        return ".".join(_initials(person.given_names)) + "." + person.family
    return person.family


def split_identity(identity: str) -> tuple[str, str]:
    """Split a credited identity into its bare name and its lifespan text.

    A composer is identified by "Name (lifespan)" and a performer by the bare
    name, which has no lifespan to separate. Both are the same shape here, with
    an empty lifespan standing for "none written".
    """
    match = _IDENTITY_PARENS.fullmatch(identity)
    return (match[1], match[2]) if match is not None else (identity, "")


# ---------------------------------------------------------------------------
# Composer display abbreviations
#
# The algorithmic rule takes the initials of every given name, which is right
# for most composers (Bach JS, Mozart WA) but wrong for many: Franz Peter
# Schubert is filed as "Schubert F", not "Schubert FP"; Louis-Hector Berlioz as
# "Berlioz H"; Edvard Hagerup Grieg as "Grieg E". Which given names a composer
# is known by is a naming convention, not a derivable fact, so it is stated
# explicitly here and applied before the algorithmic rule.
#
# Keys are composer identities exactly as they appear in the composer field
# (including the lifespan), matching the _CATALOGUES convention. A composer
# absent from this table falls back to abbreviate_person().
# ---------------------------------------------------------------------------
_COMPOSER_ABBREVIATIONS = {
    "Franz Peter Schubert (1797 - 1828)": "Schubert F",
    "Frédéric François Chopin (1810 - 1849)": "Chopin F",
    "Antonio Lucio Vivaldi (1678 - 1741)": "Vivaldi A",
    "Antonín Leopold Dvořák (1841 - 1904)": "Dvořák A",
    "Ridolfo Luigi Boccherini (1743 - 1805)": "Boccherini L",
    "Josef Anton Bruckner (1824 - 1896)": "Bruckner A",
    "Edvard Hagerup Grieg (1843 - 1907)": "Grieg E",
    "Sir Edward William Elgar (1857 - 1934)": "Elgar E",
    "Carl Maria Friedrich Ernst von Weber (1786 - 1826)": "von Weber CM",
    "Alexander Nikolayevich Scriabin (1872 - 1915)": "Scriabin A",
    "Louis-Hector Berlioz (1803 - 1869)": "Berlioz H",
    "Alexander Porfiryevich Borodin (1833 - 1887)": "Borodin A",
    "Thomas Augustine Arne (1710 - 1778)": "Arne T",
    "Charles-Camille Saint-Saëns (1835 - 1921)": "Saint-Saëns C",
    "Charles-Valentin Alkan (1813 - 1888)": "Alkan C",
    "Bernhard Henrik Crusell (1775 - 1838)": "Crusell B",
    "Ralph Vaughan Williams (1872 - 1958)": "Vaughan Williams R",
    "Alessandro Ignazio Marcello (1673 - 1747)": "Marcello A",
    "Éric Alfred Leslie Satie (1866 - 1925)": "Satie E",
    "Aram Ilyich Khachaturian (1903 - 1978)": "Khachaturian A",
    "Frederick Theodore Albert Delius (1862 - 1934)": "Delius F",
    "Monsieur de Sainte-Colombe le Fils (ca.1660 - ca.1720)": "de Sainte-Colombe M",
    "Jakob Ludwig Felix Mendelssohn-Bartholdy (1809 - 1847)": "Mendelssohn F",
    # Two different Johanns reduce to "Bach JC": Christian (1735 - 1782) and
    # Christoph (1642 - 1703). One abbreviation cannot name two people, so
    # Christian keeps the spelling the library already uses and Christoph takes
    # a distinct one. A title can then say which of the two it means.
    "Johann Christian Bach (1735 - 1782)": "Bach JC",
    "Johann Christoph Bach (1642 - 1703)": "Bach JChr",
    "Fanny Cäcilie Mendelssohn-Hensel (1805 - 1847)": "Hensel F",
    "Isaac Manuel Francisco Albéniz y Pascual (1860 - 1909)": "Albéniz I",
    # Both surnames are the family name, but the library files Granados under
    # "Granados E", so the convention is declared rather than derived: taking
    # the last word would produce "Campiña E".
    "Enrique Granados Campiña (1867 - 1916)": "Granados E",
    # The library names Shostakovich "Shostakovich D" in album titles. Deriving
    # the label from every given name would give "Shostakovich DD", which no
    # album title matches, so the one initial the library uses is declared.
    # "Dmitry Shostakovich (1906 - 1975)" is the same composer written shorter;
    # it is not configured, so it is reported as a spelling to unify rather than
    # accepted as a second identity.
    "Dmitri Dmitriyevich Shostakovich (1906 - 1975)": "Shostakovich D",
    # The same convention for other composers whose album prefixes use one
    # initial while the composer field writes every given name.
    "Achille-Claude Debussy (1862 - 1918)": "Debussy C",
    "Max Christian Friedrich Bruch (1838 - 1920)": "Bruch M",
    "Johann Wenzel Anton Stamitz (1717 - 1757)": "Stamitz J",
    "Francisco de Asís Tárrega y Eixea (1852 - 1909)": "Tárrega F",
    "Dionisio Aguado y García (1784 - 1849)": "Aguado D",
    "Mario Castelnuovo-Tedesco (1895 - 1968)": "Castelnuovo-Tedesco M",
    "Sigismund Ritter von Neukomm (1778 - 1858)": "von Neukomm S",
}


_CATALOGUES = {
    "Johann Sebastian Bach (1685 - 1750)": ("BWV ", "RV ", "Op.", "H.", "Wq.", "TWV "),
    "Wolfgang Amadeus Mozart (1756 - 1791)": ("K.", "K\u2076.", "Op."),
    "Ludwig van Beethoven (1770 - 1827)": ("Op.", "WoO ", "Hess "),
    "Franz Peter Schubert (1797 - 1828)": ("D.", "Op.", "S."),
    "Joseph Haydn (1732 - 1809)": ("Hob.", "Op."),
    "Johannes Brahms (1833 - 1897)": ("Op.", "BWV "),
    "Frédéric François Chopin (1810 - 1849)": ("B.", "Op.", "S.", "LW."),
    "Robert Schumann (1810 - 1856)": ("Op.", "B."),
    "Jakob Ludwig Felix Mendelssohn-Bartholdy (1809 - 1847)": ("Op.",),
    "Antonio Lucio Vivaldi (1678 - 1741)": ("Op.", "RV ", "BWV "),
    "George Frideric Handel (1685 - 1759)": ("Op.", "HWV ", "BWV "),
    "Domenico Scarlatti (1685 - 1757)": ("L.",),
    "Antonín Leopold Dvořák (1841 - 1904)": ("B.", "Op."),
    "Gabriel Fauré (1845 - 1924)": ("Op.",),
    "Niccolò Paganini (1782 - 1840)": ("Op.", "MS "),
    "Ridolfo Luigi Boccherini (1743 - 1805)": ("G.", "Op."),
    "Pyotr Ilyich Tchaikovsky (1840 - 1893)": ("Op.", "TH "),
    "Sergei Rachmaninoff (1873 - 1943)": ("Op.",),
    "Johann Christian Bach (1735 - 1782)": ("Op.",),
    "Georg Philipp Telemann (1681 - 1767)": ("TWV ",),
    "Jean Sibelius (1865 - 1957)": ("Op.",),
    "Achille-Claude Debussy (1862 - 1918)": ("L.", "L\u00b2.", "Op."),
    "Edvard Hagerup Grieg (1843 - 1907)": ("Op.", "EG "),
    "Josef Anton Bruckner (1824 - 1896)": ("WAB ",),
    "Joseph Maurice Ravel (1875 - 1937)": ("M.",),
    "François Couperin (1668 - 1733)": (),
    "Sir Edward William Elgar (1857 - 1934)": ("Op.",),
    "Arcangelo Corelli (1653 - 1713)": ("Op.",),
    "Tomaso Albinoni (1671 - 1751)": ("Op.",),
    "Johannes Ockeghem (ca.1410 - 1497)": (),
    "Charles-Camille Saint-Saëns (1835 - 1921)": ("R.", "Op."),
    "Carl Philipp Emanuel Bach (1714 - 1788)": ("H.", "Wq."),
    "Dmitri Dmitriyevich Shostakovich (1906 - 1975)": ("Op.",),
    "Carl Maria Friedrich Ernst von Weber (1786 - 1826)": ("J.", "Op."),
    "Gustav Mahler (1860 - 1911)": ("GMW ",),
    "Johann Nepomuk Hummel (1778 - 1837)": ("Op.", "S.", "Wq."),
    "Wilhelm Friedemann Bach (1710 - 1784)": ("F.", "BR "),
    "Richard Strauss (1864 - 1949)": ("Op.", "TrV ", "AV "),
    "Jean-Marie Leclair (1697 - 1764)": ("Op.",),
    "Alexander Nikolayevich Scriabin (1872 - 1915)": ("Op.",),
    "César-Auguste-Jean-Guillaume-Hubert Franck (1822 - 1890)": ("FWV ", "Op."),
    "Franz Liszt (1811 - 1886)": ("S.", "LW.", "Op.", "B.", "D."),
    "Dietrich Buxtehude (ca.1637 - 1707)": ("BuxWV ", "Op."),
    "Clara Schumann (1819 - 1896)": ("Op.",),
    "Muzio Clementi (1752 - 1832)": ("Op.",),
    "Charles-Valentin Alkan (1813 - 1888)": ("Op.",),
    "John Dowland (ca.1563 - 1626)": ("P.",),
    "Jean-Philippe Rameau (1683 - 1764)": ("RCT ",),
    "Max Christian Friedrich Bruch (1838 - 1920)": ("Op.",),
    "Gioacchino Rossini (1792 - 1868)": (),
    "Louis-Hector Berlioz (1803 - 1869)": ("Op.", "H."),
    "Franz Danzi (1763 - 1826)": ("P.", "Op."),
    "Henri Wieniawski (1835 - 1880)": ("Op.",),
    "Louis Spohr (1784 - 1859)": ("Op.",),
    "Louis Couperin (ca.1626 - 1661)": ("OL ",),
    "Giovanni Pierluigi da Palestrina (ca.1525 - 1594)": (),
    "Alexander Porfiryevich Borodin (1833 - 1887)": (),
    "Giuseppe Torelli (1658 - 1709)": ("G.", "Op."),
    "Sergey Prokofiev (1891 - 1953)": ("Op.",),
    "John Field (1782 - 1837)": ("H.", "Op."),
    "Alessandro Scarlatti (1660 - 1725)": ("H.", "R."),
    "Pietro Antonio Locatelli (1695 - 1764)": ("Op.",),
    "Francis Poulenc (1899 - 1963)": (),
    "Modest Mussorgsky (1839 - 1881)": (),
    "William Byrd (ca.1540 - 1623)": (),
    "Domenico Alberti (ca.1710 - 1746)": ("Op.",),
    "Max Reger (1873 - 1916)": ("Op.",),
    "Juan Crisóstomo de Arriaga (1806 - 1826)": ("Op.",),
    "Joaquín Rodrigo (1901 - 1999)": (),
    "George Onslow (1784 - 1853)": ("Op.",),
    "Giovanni Battista Pergolesi (1710 - 1736)": ("P.",),
    "Béla Bartók (1881 - 1945)": ("Sz.", "Op."),
    "Josquin des Prez (ca.1450 - 1521)": (),
    "Thomas Augustine Arne (1710 - 1778)": ("Op.",),
    "Carl Czerny (1791 - 1857)": ("Op.",),
    "Leonardo Leo (1694 - 1744)": ("L.",),
    "Johann Joachim Quantz (1697 - 1773)": (),
    "Eugène Ysaÿe (1858 - 1931)": ("Op.",),
    "Carl Reinecke (1824 - 1910)": ("Op.",),
    "Antonio Salieri (1750 - 1825)": (),
    "Francesco Geminiani (1687 - 1762)": ("Op.", "H."),
    "Carl Philipp Stamitz (1745 - 1801)": ("Op.",),
    "Bedřich Smetana (1824 - 1884)": ("Op.", "B."),
    "Joaquín Turina (1882 - 1949)": ("Op.",),
    "Bohuslav Martinů (1890 - 1959)": ("H.",),
    "Heinrich Ignaz Franz Biber (1644 - 1704)": (),
    "Jan Ladislav Dussek (1760 - 1812)": ("Op.",),
    "Francesco Onofrio Manfredini (1684 - 1762)": ("Op.",),
    "August Gottfried Ritter (1811 - 1885)": ("Op.",),
    "Johann Christoph Friedrich Bach (1732 - 1795)": ("BR ",),
    "Francesco Durante (1684 - 1755)": (),
    "Darius Milhaud (1892 - 1974)": ("Op.",),
    "Franz Anton Hoffmeister (1754 - 1812)": (),
    "Ferdinand Ries (1784 - 1838)": ("Op.",),
    "Henri Vieuxtemps (1820 - 1881)": ("Op.",),
    "Antonio Casimir Cartellieri (1772 - 1807)": (),
    "Monsieur de Sainte-Colombe le Fils (ca.1660 - ca.1720)": (),
    "Robert Volkmann (1815 - 1883)": ("Op.",),
    "Mauro Giuliani (1781 - 1829)": ("Op.",),
    "Jules Émile Frédéric Massenet (1842 - 1912)": ("Op.",),
    "Samuel Barber (1910 - 1981)": ("Op.",),
    "Giuseppe Tartini (1692 - 1770)": (),
    "Anton Arensky (1861 - 1906)": ("Op.",),
    "Edward MacDowell (1860 - 1908)": ("Op.",),
    "Anton Reicha (1770 - 1836)": ("Op.",),
    "Heitor Villa-Lobos (1887 - 1959)": (),
    "Carl Nielsen (1865 - 1931)": ("FS ", "Op."),
    "Franz Benda (1709 - 1786)": (),
    "Henry Purcell (1659 - 1695)": ("Z.",),
    "Édouard-Victoire-Antoine Lalo (1823 - 1892)": ("Op.",),
    "Fanny Cäcilie Mendelssohn-Hensel (1805 - 1847)": ("H.", "Op."),
    "Johann Joseph Fux (ca.1660 - 1741)": ("K.",),
    "Georges Bizet (1838 - 1875)": ("Op.",),
    "Georg Böhm (1661 - 1733)": (),
    "Gustav Holst (1874 - 1934)": ("Op.", "H."),
    "Franz Krommer (1759 - 1831)": ("Op.",),
    "Armand-Louis Couperin (1727 - 1789)": ("Op.",),
    "Friedrich Nietzsche (1844 - 1900)": ("Op.",),
    "Johann Pachelbel (1653 - 1706)": ("P.",),
    "Marc-Antoine Charpentier (1643 - 1704)": ("H.",),
    "Fernando Sor (1778 - 1839)": ("Op.",),
    "Michele Mascitti (ca.1664 - 1760)": ("Op.",),
    "Hans Pfitzner (1869 - 1949)": ("Op.",),
    "Hugo Wolf (1860 - 1903)": (),
    "Antonio Rosetti (ca.1750 - 1792)": ("Op.",),
    "Adolf von Henselt (1814 - 1889)": ("Op.",),
    "Bernhard Henrik Crusell (1775 - 1838)": ("Op.",),
    "Aram Ilyich Khachaturian (1903 - 1978)": ("Op.",),
    "Ralph Vaughan Williams (1872 - 1958)": (),
    "Unico Wilhelm van Wassenaer (1692 - 1766)": (),
    "Andreas Romberg (1767 - 1821)": ("Op.",),
    "Leroy Anderson (1908 - 1975)": (),
    "Manuel de Falla (1876 - 1946)": (),
    "Saverio Mercadante (1795 - 1870)": ("Op.",),
    "Johann Gottlieb Graun (1703 - 1771)": (),
    "Vincent d'Indy (1851 - 1931)": ("Op.",),
    "Jean-Xavier Lefèvre (1763 - 1829)": (),
    "Ottorino Respighi (1879 - 1936)": ("P.",),
    "Alessandro Ignazio Marcello (1673 - 1747)": (),
    "Tommaso Giordani (ca.1735 - 1806)": ("Op.",),
    "Joachim Raff (1822 - 1882)": ("Op.",),
    "Georg Benda (1722 - 1795)": (),
    "Giuseppe Ferlendis (1755 - 1810)": (),
    "Christoph Willibald Gluck (1714 - 1787)": ("Wq.",),
    "Jean-Frédéric Edelmann (1749 - 1794)": ("Op.",),
    "Giovanni Paisiello (1740 - 1816)": (),
    "Amédée-Ernest Chausson (1855 - 1899)": ("Op.",),
    "Isaac Manuel Francisco Albéniz y Pascual (1860 - 1909)": ("Op.",),
    "Johann Kaspar Mertz (1806 - 1856)": ("Op.",),
    "Johan Agrell (1701 - 1765)": ("Op.",),
    "Johann David Heinichen (1683 - 1729)": ("S.",),
    "Anna Bon di Venezia (1738 - after 1769)": ("Op.",),
    "Johann Caspar Ferdinand Fischer (1656 - 1746)": (),
    "John Stanley (1712 - 1786)": ("Op.",),
    "Emanuel Aloys Förster (1748 - 1823)": ("Op.",),
    "Michael Haydn (1737 - 1806)": ("P.",),
    "Leopold Mozart (1719 - 1787)": (),
    "Claude-Bénigne Balbastre (1724 - 1799)": (),
    "Frederick Theodore Albert Delius (1862 - 1934)": (),
    "Ernest Bloch (1880 - 1959)": ("B.",),
    "Charles Gounod (1818 - 1893)": (),
    "Nikolay Medtner (1880 - 1951)": ("Op.",),
    "Arnold Franz Walter Schoenberg (1874 - 1951)": ("Op.",),
    "Ignaz Holzbauer (1711 - 1783)": ("Op.",),
    "Ernst Theodor Amadeus Hoffmann (1776 - 1822)": ("AV ",),
    "Pablo de Sarasate (1844 - 1908)": ("Op.",),
    "Gaetano Brunetti (1744 - 1798)": ("Op.",),
    "Ignaz Pleyel (1757 - 1831)": (),
    "Heinrich Baermann (1784 - 1847)": ("Op.",),
    "Jiří Družecký (1745 - 1819)": (),
    "Enrique Granados Campiña (1867 - 1916)": ("Op.",),
    "Anton Rubinstein (1829 - 1894)": ("Op.",),
    "Giovanni Battista Sammartini (ca.1700 - 1775)": ("Op.",),
    "Éric Alfred Leslie Satie (1866 - 1925)": (),
    "Antonio Soler (1729 - 1783)": ("R.",),
    "Francisco de Asís Tárrega y Eixea (1852 - 1909)": (),
    "Giuseppe Sammartini (1695 - 1750)": ("Op.",),
    "Johan Svendsen (1840 - 1911)": ("Op.",),
    "Sergey Taneyev (1856 - 1915)": ("Op.",),
    "Thomas Tallis (ca.1505 - 1585)": (),
    "Amy Marcy Beach (1867 - 1944)": ("Op.",),
    "Ignaz Moscheles (1794 - 1870)": ("Op.",),
    "Jiri Antonín Benda (1722 - 1795)": (),
    "Josef Suk (1874 - 1935)": ("Op.",),
    "Gaetano Donizetti (1797 - 1848)": (),
    "Johann Philipp Krieger (1649 - 1725)": (),
    "Ernő Dohnányi (1877 - 1960)": ("Op.",),
    "Joseph Woelfl (1773 - 1812)": ("Op.",),
    "Charles Villiers Stanford (1852 - 1924)": ("Op.",),
    "Joseph Martin Kraus (1756 - 1792)": ("VB ",),
    "Giovanni Battista Viotti (1755 - 1824)": ("Op.",),
    "Hyacinthe Jadin (1776 - 1800)": ("Op.",),
    "Giuseppe Verdi (1813 - 1901)": (),
    "Nikolay Rimsky-Korsakov (1844 - 1908)": ("Op.",),
    "Erich Wolfgang Korngold (1897 - 1957)": ("Op.",),
    "Emmanuel Chabrier (1841 - 1894)": ("D.",),
    "Clhille-Claude Debussy (1862 - 1918)": ("L.",),
    "Leoš Janáček (1854 - 1928)": (),
    "Guillaume Lekeu (1870 - 1894)": (),
    "Bartolomeo Campagnoli (1751 - 1827)": ("Op.",),
    "Charles-Auguste de Bériot (1802 - 1870)": ("Op.",),
    "Arnold Bax (1883 - 1953)": (),
    "Friedrich Wilhelm Kalkbrenner (1785 - 1849)": ("Op.",),
    "Anton Wranitzky (1761 - 1820)": ("Op.",),
    "Zoltán Kodály (1882 - 1967)": ("K.", "Op."),
    "Aleksandr Glazunov (1865 - 1936)": ("Op.",),
    "Dionisio Aguado y García (1784 - 1849)": ("Op.",),
    "Johann Christoph Bach (1642 - 1703)": (),
    "Jenő Hubay (1858 - 1937)": ("Op.",),
    "Léon Boëllmann (1862 - 1897)": ("Op.",),
    "Antonio Gallassi (ca.1750 - after 1790)": (),
    "Mikhail Glinka (1804 - 1857)": (),
    "Domenico Cimarosa (1749 - 1801)": (),
    "Igor Fyodorovich Stravinsky (1882 - 1971)": (),
    "Benjamin Britten (1913 - 1976)": ("Op.",),
    "Albert Roussel (1869 - 1937)": ("Op.", "L."),
    "Pierre de La Rue (1452 - 1518)": (),
    "Alban Berg (1885 - 1935)": (),
    "Joseph Joachim (1831 - 1907)": ("Op.",),
    "Sophia Dussek (1775 - ca.1831)": ("Op.",),
    "François-Joseph Gossec (1734 - 1829)": (),
    "Anton Thadäus Johann Nepomuk Stamitz (1750 - ca.1804)": (),
    "Ludwig August Lebrun (1752 - 1790)": (),
    "Carl Ditters von Dittersdorf (1739 - 1799)": ("L.",),
    "Mario Castelnuovo-Tedesco (1895 - 1968)": ("Op.",),
    "Franz Xaver Wolfgang Mozart (1791 - 1844)": ("Op.",),
    "Jacques Offenbach (1819 - 1880)": ("Op.",),
    "Samuel Scheidt (1587 - 1654)": (),
    "Christopher Tye (ca.1505 - before 1573)": (),
    "François-Adrien Boieldieu (1775 - 1834)": (),
    "Ferruccio Busoni (1866 - 1924)": ("Op.", "BV "),
    "György Ligeti (1923 - 2006)": (),
    "William Walton (1902 - 1983)": ("Op.",),
    "Leopold Hofmann (1738 - 1793)": (),
    "Nicolas Chédeville (1705 - 1782)": ("RV ",),
    "Karol Szymanowski (1882 - 1937)": ("Op.",),
    "Carl Goldmark (1830 - 1915)": ("Op.",),
    "Giovanni Zamboni (ca.1664 - ca.1721)": ("Op.",),
    "Franz Xaver Neruda (1843 - 1915)": ("Op.",),
    "Reinhold Glière (1875 - 1956)": ("Op.",),
    "Vítězslav Novák (1870 - 1949)": ("Op.",),
    "Johann Friedrich Reichardt (1752 - 1814)": (),
    "Jan Václav Voříšek (1791 - 1825)": ("Op.",),
    "Franz Paul Lachner (1803 - 1890)": (),
    "Christian Sinding (1856 - 1941)": ("Op.",),
    "John Sheppard (ca.1515 - 1558)": (),
    "Sigismund Ritter von Neukomm (1778 - 1858)": ("Op.",),
    "Moritz Moszkowski (1854 - 1925)": ("Op.",),
    "Jacques Ibert (1890 - 1962)": (),
    "Nicola Antonio Porpora (1686 - 1768)": (),
    "Wilhelm Berger (1861 - 1911)": ("Op.",),
    "Johan Wikmanson (1753 - 1800)": ("Op.",),
    "Louise Farrenc (1804 - 1875)": ("Op.",),
    "Sigismond Thalberg (1812 - 1871)": ("Op.",),
    "Roman Hoffstetter (1742 - 1815)": ("Hob.",),
    "Jean-Michel Damase (1928 - 2013)": (),
    "Nino Rota (1911 - 1979)": (),
    "Gregorio Allegri (1582 - 1652)": (),
    "Ivan Khandoshkin (1747 - 1804)": (),
    "Charles Ives (1874 - 1954)": (),
    "Franz Berwald (1796 - 1868)": ("Op.",),
    "Tor Aulin (1866 - 1914)": ("Op.",),
    "George Enescu (1881 - 1955)": ("Op.",),
    "Johann Ludwig Krebs (1713 - 1780)": (),
    "Michelangelo Galilei (1575 - ?)": (),
    "Henri Casadesus (1879 - 1947)": (),
    "Gaspar Cassadó (1897 - 1966)": (),
    "Johann Wenzel Anton Stamitz (1717 - 1757)": (),
    "Gottfried Heinrich Stölzel (1690 - 1749)": (),
    "Frank Bridge (1879 - 1941)": ("H.",),
    "Jean Delphin Alard (1815 - 1888)": ("Op.",),
    "Joseph Achron (1886 - 1943)": ("Op.",),
    "Bruno Walter (1876 - 1962)": (),
    "Franz Joseph Clement (1780 - 1842)": ("Op.",),
    "Sylvio Lazzari (1857 - 1944)": ("Op.",),
    "Johann Peter Fick (1708 - 1743)": (),
    "Joseph Reicha (1752 - 1795)": ("Op.",),
    "Johann Matthias Sperger (1750 - 1812)": (),
    "Alberto Ginastera (1916 - 1983)": (),
    "Władysław Żeleński (1837 - 1921)": ("Op.",),
    "Sigismond Stojowski (1869 - 1946)": ("Op.",),
    "Franz Xaver Richter (1709 - 1789)": (),
    "Mikalojus Konstantinas Čiurlionis (1875 - 1911)": (),
    "František Xaver Pokorný (1729 - 1794)": ("G.",),
    "Federigo Fiorillo (1755 - ca.1823)": (),
    "Johann Gottfried Müthel (1728 - 1788)": (),
    "Arthur Honegger (1892 - 1955)": ("H.",),
    "Paul Hindemith (1895 - 1963)": ("Op.",),
    "François Devienne (1759 - 1803)": (),
    "Julius Conus (1869 - 1942)": (),
    "Adrian Shaposhnikov (1887 - 1967)": (),
    "Jean-Baptiste Krumpholz (1742 - 1790)": ("Op.",),
    "Johann Baptist Georg Neruda (ca.1708 - ca.1780)": (),
    "Wilhelm Stenhammar (1871 - 1927)": ("Op.",),
    "Fritz Kreisler (1875 - 1962)": (),
    "Josef Gabriel Rheinberger (1839 - 1901)": (),
    "Sir Arthur Edward Drummond Bliss (1891 - 1975)": ("F.",),
    "Johann Rudolf Zumsteeg (1760 - 1802)": (),
    "George Gershwin (1898 - 1937)": (),
    "Friedrich Gulda (1930 - 2000)": (),
    "Nicholas Charles Bochsa (1789 - 1856)": ("Op.",),
    "Edgar Meyer (1960 - )": (),
    "Clémence de Grandval (1828 - 1907)": (),
    "Jacob Obrecht (ca.1457 - 1505)": (),
    "Antoine Busnois (ca.1430 - 1492)": (),
    "Rodion Shchedrin (1932 - 2025)": ("Op.",),
    "Loyset Compère (ca.1445 - 1518)": (),
    "Alexander Agricola (ca.1445 - 1506)": (),
    "Davide Perez (1711 - 1778)": (),
    "Franz Strauss (1822 - 1905)": ("Op.",),
    "William Mundy (ca.1529 - 1591)": (),
    "Tomaso Antonio Vitali (1663 - 1745)": (),
    "Anton Heiller (1923 - 1979)": (),
    "Felice Anerio (1560 - 1614)": (),
    "Ruggiero Giovannelli (ca.1560 - 1625)": (),
    "Giovanni Bernardino Nanino (ca.1560 - 1623)": (),
    "Aleksander Zarzycki (1834 - 1895)": ("Op.",),
    "Louise Reichardt (1779 - 1826)": (),
    "Antonio Lotti (ca.1667 - 1740)": (),
    "Aaron Copland (1900 - 1990)": (),
    "Sir Malcolm Henry Arnold (1921 - 2006)": ("Op.",),
    "Roland Dyens (1955 - )": (),
    "Giovanni Gabrieli (ca.1557 - 1612)": (),
    "Heinrich Schütz (1585 - 1672)": ("Op.",),
    "Johann Peter Salomon (1745 - 1815)": (),
    "Mana-Zucca (1885 - 1981)": ("Op.",),
    "Abraham Goldfaden (1840 - 1908)": (),
    "Charles William Miller (1939 - 1980)": (),
    "Johann Schelle (1648 - 1701)": (),
    "Anton Eberl (1765 - 1807)": (),
    "Ferdinando Carulli (1770 - 1841)": ("Op.",),
    "David Popper (1843 - 1913)": ("Op.",),
    "Robert Morton (ca.1430 - ca.1480)": (),
    "Philippe Basiron (ca.1449 - 1491)": (),
    "Johannes Pullois (? - 1478)": (),
    "Matthaeus Pipelare (1450 - 1515)": (),
    "Gilles Binchois (ca.1400 - 1460)": (),
    "Jacobus Barbireau (1455 - 1491)": (),
    "Georg Muffat (1653 - 1704)": (),
    "Luigi Cherubini (1760 - 1842)": (),
    "Vincenzo Bellini (1801 - 1835)": (),
    "Henry Charles Litolff (1818 - 1891)": ("Op.",),
    "Johannes Ghiselin (ca.1455 - ca.1511)": (),
    "Elias Parish-Alvars (1808 - 1849)": ("Op.",),
    "Félix Godefroid (1818 - 1897)": ("Op.",),
    "Alphonse Hasselmans (1845 - 1912)": ("Op.",),
    "Carlos Salzedo (1885 - 1961)": ("Op.",),
    "Jesús Guridi (1886 - 1961)": (),
    "Oscar Franz (1843 - 1886)": ("Op.",),
    "Heinrich Wilhelm Ernst (1812 - 1865)": ("Op.", "D."),
}

_INSTRUMENTS = (
    "Piano",
    "Fortepiano",
    "Harpsichord",
    "Clavichord",
    "Organ",
    "Celesta",
    "Violin",
    "Viola",
    "Cello",
    "Double Bass",
    "Viol",
    "Viola da Gamba",
    "Flute",
    "Transverse Flute",
    "Alto Flute",
    "Piccolo",
    "Recorder",
    "Oboe",
    "Oboe d'Amore",
    "English Horn",
    "Cor Anglais",
    "Clarinet",
    "Basset-Horn",
    "Bass Clarinet",
    "Basset Clarinet",
    "Bassoon",
    "Contrabassoon",
    "Saxophone",
    "Horn",
    "Trumpet",
    "Cornet",
    "Flugelhorn",
    "Trombone",
    "Bass Trombone",
    "Tuba",
    "Euphonium",
    "Harp",
    "Guitar",
    "Lute",
    "Theorbo",
    "Mandolin",
    "Timpani",
    "Percussion",
    "Celeste",
    "Cembalo",
    "Glass Harmonica",
    "Accordion",
    "Harmonium",
    "Viola d'Amore",
    "Oboe d'Amore",
    "Natural Horn",
    "Natural Trumpet",
    "Traverso",
    "Keyboard",
    "Lute-Harpsichord",
    "Pedal Harpsichord",
    "Portuguese Guitar",
    "Cello da Spalla",
    "Chalumeaux",
    "Lire Organizzate",
    "Violino Piccolo",
    "Piccolo Cello",
)
_VOICES = (
    "Voice",
    "Soprano",
    "Boy Soprano",
    "Mezzo-Soprano",
    "Alto",
    "Contralto",
    "Countertenor",
    "Tenor",
    "Baritone",
    "Bass-Baritone",
    "Barytone",
    "Bass",
    "Narrator",
    "Speech",
)
_COLLECTIVES = (
    "Orchestra",
    "String Orchestra",
    "Chamber Orchestra",
    "Strings",
    "Choir",
    "Chorus",
    "Mixed Chorus",
    "Male Chorus",
    "Female Chorus",
    "Children's Chorus",
    "Basso Continuo",
    "Continuo",
    "Brass Band",
    "Wind Band",
    # A group of string players credited as a body rather than named one by one.
    # "String Quartet" and friends are the standard way to credit a quartet on a
    # chamber recording, and they describe the ensemble, not four instruments.
    "String Quartet",
    "String Trio",
    "String Quintet",
    "Piano Trio",
    "Piano Quartet",
    "Piano Quintet",
    "Wind Quartet",
    "Wind Quintet",
    "Wind Sextet",
    "Brass Quintet",
    "Wind Ensemble",
    "String Ensemble",
    "Chamber Ensemble",
    "Mixed Choir",
    "Double Mixed Chorus",
    "A Cappella Chorus",
    "Chamber Winds",
    "Harmonie",
)
_KINDS: dict[str, PartKind] = {
    **dict.fromkeys(_INSTRUMENTS, "instrument"),
    **dict.fromkeys(_VOICES, "voice"),
    **dict.fromkeys(_COLLECTIVES, "collective"),
}
# What may follow a counted type name in an album title without being part of
# it: a catalogue number ("Concerti à cinque Op.9"), a source ("Pieces from
# Op.76"), a group of forces the label already carries, or a dash trailer. The
# count term is what is left once these are removed.
_PLURAL_TAIL = re.compile(
    r"(?:"
    r"\s+from\s+.*"
    r"|\s+(?:Op\.|BWV|K\.|KV\.|RV|WoO|Hob\.|D\.|L\.|MWV|Anh\.|FWV|WAB|WWV|AV|HWV)\s*[0-9].*"
    r"|\s+à\s+\w+.*"
    r")+$",
    re.IGNORECASE,
)
_ALIASES = {
    **{atom + "s": atom for atom in _INSTRUMENTS + _VOICES if not atom.endswith("s")},
    "Double Basses": "Double Bass",
    "Basses": "Bass",
    "Cors Anglais": "Cor Anglais",
    "Orchestras": "Orchestra",
    "Choirs": "Choir",
    "Choruses": "Chorus",
    "Mixed Choruses": "Mixed Chorus",
    "Male Choruses": "Male Chorus",
    "Female Choruses": "Female Chorus",
    "Children's Choruses": "Children's Chorus",
    "Mezzo-soprano": "Mezzo-Soprano",
    "Mezzo Soprano": "Mezzo-Soprano",
    # Spellings that occur in real tags. Each maps to the atom it plainly means;
    # none of them is an ambiguity between two different instruments.
    "Bariton": "Baritone",
    "Pianofort": "Piano",
    "Pianoforte": "Piano",
    "Fortpiano": "Fortepiano",
    "Sporano": "Soprano",
    "Siprano": "Soprano",
    "Mezzo Sopano": "Mezzo-Soprano",
    "Alts": "Alto",
    "Tenos": "Tenor",
    "Counter-tenor": "Countertenor",
    "Mixed Chrous": "Mixed Chorus",
    "Chrous": "Chorus",
    "Mixed Choir": "Mixed Chorus",
    "Double Mixed Chorus": "Mixed Chorus",
    "A Cappella Chorus": "Chorus",
    "Harmonie": "Wind Ensemble",
    "Violas da Gamba": "Viola da Gamba",
    "Basset Horns": "Basset-Horn",
    "Lute-harpsichord": "Lute-Harpsichord",
    "Mandoline": "Mandolin",
    "Transverse": "Transverse Flute",
    "Traversos": "Traverso",
    "Trasverse Flutes": "Transverse Flute",
    "Tansverse Flute": "Transverse Flute",
    "Trnasverse Flute": "Transverse Flute",
    "Cor anglais": "Cor Anglais",
    "Oboe d'amore": "Oboe d'Amore",
    "Viola d'amore": "Viola d'Amore",
    "Oboe d'amour": "Oboe d'Amore",
    "Viola d'amour": "Viola d'Amore",
    "Accordin": "Accordion",
    "Harpsihord": "Harpsichord",
    "Clavichod": "Clavichord",
    "Orchestrea": "Orchestra",
    "Orchrestra": "Orchestra",
    "Orechestra": "Orchestra",
    "Orhcestra": "Orchestra",
    "Orcheatra": "Orchestra",
    "Vioin": "Violin",
    "Vioins": "Violin",
    "Baroque Violins": "Violin",
    "Natural Horns": "Natural Horn",
    "Basso Concinuo": "Basso Continuo",
    "Continuo": "Basso Continuo",
    "Monteilet": "Theorbo",
    "Keyboard": "Piano",
    "Rezitation": "Narrator",
}


def _mentions(text: str, marker: str) -> bool:
    """Whether a text names a marker, ignoring case and surrounding punctuation.

    The marker is the phrase a collection is known by and the text is whatever a
    work carries. Case is ignored because neither side is consistent about it,
    and the marker may be flanked by the punctuation of a longer label —
    "(No.1 from Das Orgel-Büchlein), BWV 599" — so the two are compared as
    substrings rather than as whole strings.
    """
    return marker.lower() in text.lower()


@dataclass(frozen=True)
class Policy:
    mappings: Mapping[str, FormatMapping] = field(default_factory=lambda: DEFAULT_MAPPINGS)
    catalogues: Mapping[str, tuple[str, ...]] = field(
        default_factory=lambda: MappingProxyType(_CATALOGUES)
    )
    name_exceptions: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType(
            {
                "Jakob Ludwig Felix Mendelssohn-Bartholdy": "Felix Mendelssohn",
            }
        )
    )
    surname_particles: tuple[str, ...] = (
        "van der",
        "van",
        "von",
        "de",
        "da",
        "des",
        "del",
        "di",
    )
    name_titles: tuple[str, ...] = ("Sir", "Dame", "Dr.")
    composer_abbreviations: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType(_COMPOSER_ABBREVIATIONS)
    )
    abbreviate_composer: Callable[[Person], str] = abbreviate_person
    composer_prefix: Callable[[Person, bool], str] = person_prefix
    performer_label: Callable[[Person, bool], str] = person_prefix
    scoring_kinds: Mapping[str, PartKind] = field(default_factory=lambda: MappingProxyType(_KINDS))
    scoring_aliases: Mapping[str, str] = field(default_factory=lambda: MappingProxyType(_ALIASES))
    keyboard_atoms: tuple[str, ...] = ("Piano", "Fortepiano", "Harpsichord", "Organ")
    choir_atoms: tuple[str, ...] = (
        "Choir",
        "Chorus",
        "Mixed Chorus",
        "Male Chorus",
        "Female Chorus",
    )
    ensemble_pools: tuple[tuple[str, ...], ...] = (("Violin", "Viola", "Cello", "Double Bass"),)
    ensemble_name_patterns: tuple[str, ...] = (
        r"\b(?:Quartet|Quartett|Quintet|Ensemble|Orchestra|Choir|Chorus|Philharmonic|Musici|Musiciens|Camerata|Consort|Soloists|Singers|Players)\b",
    )
    performer_kind_overrides: Mapping[str, PerformerKind] = field(
        default_factory=lambda: MappingProxyType(
            {
                "I Musici": "ensemble",
            }
        )
    )
    max_named_composers: int = 3
    max_listed_works: int = 6
    various_composers_label: str = "Various Artists"
    allow_instrumental_ensemble_credit: bool = True
    min_conductors: int = 0
    max_conductors: int | None = None
    require_catalogues: bool = False
    require_multi_composer_prefixes: bool = True
    allow_excerpts: bool = True
    # Composer values that name something other than a person. Each is matched
    # exactly and bypasses the lifespan grammar, because the value is complete in
    # itself: "Various Artists" is the whole identity, not a person missing a
    # birth year. Anything not listed here must carry a lifespan.
    non_person_composers: frozenset[str] = frozenset(
        {
            "Various Artists",
            "(audiences)",
            "unknown",
            "anonymous",
            "Strauss Family",
            "Stauss Family",
            "",
        }
    )
    # Groupings that name a genre without listing its forces. Art song is the
    # common case: a whole album is filed simply as "Lied", while the singer and
    # pianist are named individually in the artist field. A bare genre is not
    # enough to derive a scoring, so the implied one is declared here rather than
    # guessed per track.
    grouping_defaults: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType(
            {
                "Lied": "Voice and Piano",
                "Mélodie": "Voice and Piano",
                "Song": "Voice and Piano",
                "Aria": "Voice and Orchestra",
                "Concert Aria": "Voice and Orchestra",
                "Solo Piano": "Piano",
                "Solo Violin": "Violin",
                "Solo Harpsichord": "Harpsichord",
                "Solo Organ": "Organ",
                "Solo Guitar": "Guitar",
                "Solo Harp": "Harp",
            }
        )
    )
    # Groupings that mark a track as not part of the musical programme: applause,
    # spoken introductions, announcements. They are checked as tracks like any
    # other, but they are left out of the album's program and expected-name
    # derivation, because album titles never list them.
    excluded_groupings: frozenset[str] = frozenset({"Applause", "Speak", "Recitation"})
    # Titles that are not musical works at all. A live recording files applause as
    # its own track, sometimes titled "Tuning and Applause", and the composer field
    # carries the sentinel "(audiences)" rather than a composer, because no one
    # composed it. Album titles never list such a track, and it has no work
    # structure to check, so it is excluded from the program and the name
    # derivation while still being reported as a track in its own right.
    non_music_titles: tuple[str, ...] = (
        r"applause",
        r"tuning",
        r"spoken (?:introduction|announcement)",
        r"silence",
        r"noise",
        r"coughing",
    )
    family_count_names: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType(
            {
                "piano_sonata": "Piano Sonatas",
                "quintet": "Quintets",
                "clarinet_quintet": "Clarinet Quintets",
                "string_quartet": "String Quartets",
            }
        )
    )
    family_group_categories: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType(
            {
                "piano_sonata": "Sonata",
                "quintet": "Quintet",
                "clarinet_quintet": "Clarinet Quintet",
                "string_quartet": "String Quartet",
            }
        )
    )
    # Type names whose plural is not the English one. Album titles count works
    # by type ("2 Piano Concertos") and a few of those types are Italian words
    # whose plural the library writes the Italian way. The user named the three
    # that matter — concerti grossi, divertimenti, intermezzi — and the table
    # carries the rest of the same family so a new one is a one-line addition
    # rather than a change to the pluraliser.
    #
    # This table declares *which words may take an Italian plural*, not what
    # that plural is; the ending is inflected by rule so the word keeps its
    # capital, and both the English and the Italian plural are accepted, because
    # the library uses one or the other for the same type ("12 Concerti" and
    # "3 Concerti Grossi" alongside "40 Piano Concertos").
    italian_plurals: frozenset[str] = frozenset(
        {
            "concerto",
            "concerto grosso",
            "grosso",
            "divertimento",
            "intermezzo",
            "sinfonia",
            "sonata",
            "toccata",
            "cantata",
            "partita",
            "aria",
            "ricercar",
            "ricercare",
            "preludio",
            "mottetto",
            "madrigale",
        }
    )
    # Words that end in -o or -a but are English loanwords in this repertoire,
    # so the Italian plural is wrong for them: the library writes "Piano Trios",
    # not "Piano Trii". A loanword never takes the Italian ending, even when its
    # own word is in the table above.
    plural_loanwords: frozenset[str] = frozenset(
        {
            "trio",
            "duo",
            "solo",
            "piano",
            "cello",
            "oboe",
            "violino",
        }
    )
    # Collections an album may be titled by instead of naming its works. The
    # user's fourth form: "for a complete set of works, use the set's name".
    # The library uses this heavily — "Little Organ Book" for a whole disc of
    # the Orgelbüchlein chorales — and the name is a translation, so it cannot
    # be derived from the labels: the label says "Das Orgel-Büchlein" and the
    # title says "Little Organ Book". Each entry pairs the name a title uses
    # with the text its works carry, so a title is only accepted against works
    # that really come from that collection.
    collections: Mapping[tuple[str, str], tuple[str, ...]] = field(
        default_factory=lambda: MappingProxyType(
            {
                ("Little Organ Book", "Das Orgel-Büchlein"): ("Orgel-Büchlein", "Orgelbüchlein"),
                ("The Well-Tempered Clavier Book I", "Das Wohltemperierte Klavier I"): (
                    "Well-Tempered Clavier Book I",
                    "Wohltemperierte Klavier I",
                ),
                ("The Well-Tempered Clavier Book II", "Das Wohltemperierte Klavier II"): (
                    "Well-Tempered Clavier Book II",
                    "Wohltemperierte Klavier II",
                ),
            }
        )
    )
    # A title may gather a whole programme under one term naming the medium it
    # is played on: "Piano Works", "Organ Works", "Lute Works", "Orchestral
    # Works". This is the user's third form, and it is checked against the
    # grouping the tracks already carry — "Piano Works" is a legal name when
    # every work is grouped as something played on the piano — so the term is
    # not trusted on its own.
    #
    # Each entry declares which instruments a medium covers. The instruments
    # are the ones the groupings use, taken from the library. A medium also
    # covers a work scored for that instrument plus others: "Orchestral Works"
    # covers a cello concerto, because an orchestra plays it.
    medium_scopes: Mapping[str, frozenset[str]] = field(
        default_factory=lambda: MappingProxyType(
            {
                "Piano": frozenset({"Piano", "Piano Four Hands", "2 Pianos"}),
                "Fortepiano": frozenset({"Fortepiano", "Fortepiano Four Hands", "2 Fortepianos"}),
                "Harpsichord": frozenset({"Harpsichord", "2 Harpsichords"}),
                "Clavichord": frozenset({"Clavichord", "2 Clavichords"}),
                "Organ": frozenset({"Organ", "Organ Four Hands", "2 Organs"}),
                "Keyboard": frozenset(
                    {
                        "Piano",
                        "Fortepiano",
                        "Harpsichord",
                        "Clavichord",
                        "Organ",
                        "Piano Four Hands",
                        "Fortepiano Four Hands",
                        "2 Pianos",
                        "2 Harpsichords",
                    }
                ),
                "Lute": frozenset({"Lute", "2 Lutes"}),
                "Guitar": frozenset({"Guitar", "2 Guitars"}),
                "Violin": frozenset({"Violin", "2 Violins"}),
                "Cello": frozenset({"Cello", "2 Cellos"}),
                "Flute": frozenset({"Flute", "2 Flutes"}),
                "Trumpet": frozenset({"Trumpet", "2 Trumpets"}),
                # A medium may be a family rather than one instrument. "String
                # Works" covers a disc of string quartets, whose groupings name
                # the four players and never the word "Strings".
                "String": frozenset(
                    {"Violin", "Viola", "Cello", "Double Bass", "2 Violins", "String Quartet"}
                ),
                "Orchestral": frozenset({"Orchestra", "Strings"}),
                "Choral": frozenset({"Chorus", "Choir", "Mixed Chorus"}),
                "Vocal": frozenset({"Voice", "Chorus", "Choir", "Mixed Chorus"}),
            }
        )
    )
    # Terms that name no medium but a range of media, and so are never a legal
    # title for a programme on their own account. "Chamber Music" says the works
    # are chamber works, which is a fact about the number of players and not
    # about any one of them, and every work on the disc could be checked against
    # a different instrument. They are declared here so the reason they are not
    # accepted is recorded rather than left to look like an oversight.
    medium_terms_refused: frozenset[str] = frozenset({"Chamber", "Instrumental", "Sacred"})
    # The series names an album may be titled by when it is one volume of a
    # publisher's complete edition. This is the user's second form: a title that
    # names the publisher's set and then says briefly what the volume holds —
    # "The Complete Edition (Hänssler) (CD 097) Organ Chorales from the
    # Neumeister Collection" — and carries no performer, because the set is the
    # subject rather than the recording.
    #
    # A series name cannot be derived from anything in the tags: it is the
    # publisher's own branding, chosen when the box was issued. It is therefore
    # declared, and the declaration is what makes such a title checkable at all.
    release_series: frozenset[str] = frozenset(
        {
            "The Complete Edition (Hänssler)",
            "The Complete Edition (DG)",
            "The Real Chopin",
            "Lieder Edition (Hyperion)",
            "The Edition (Philips)",
        }
    )

    def __post_init__(self) -> None:
        if self.max_named_composers < 1 or self.max_listed_works < 1:
            raise ValueError("Naming thresholds must be positive.")
        if self.min_conductors < 0 or (
            self.max_conductors is not None and self.max_conductors < self.min_conductors
        ):
            raise ValueError("Invalid conductor bounds.")
        if any(not prefix for prefixes in self.catalogues.values() for prefix in prefixes):
            raise ValueError("Catalogue prefixes must not be empty.")
        for pattern in self.ensemble_name_patterns:
            re.compile(pattern)
        for pattern in self.non_music_titles:
            re.compile(pattern)
        # Every configured key is a composer identity, so every key must carry a
        # lifespan that satisfies the strict grammar. A key that does not is a
        # configuration mistake, and the message names it before any tag is read.
        for identity in (*self.catalogues, *self.composer_abbreviations):
            if identity in self.non_person_composers:
                continue
            match = _IDENTITY_PARENS.fullmatch(identity)
            if match is None:
                raise ValueError(f"Configured composer {identity!r} must carry a lifespan.")
            try:
                parse_lifespan(match[2])
            except ParseError as error:
                raise ValueError(f"Configured composer {identity!r}: {error}") from error
        # A label names a composer, so two configured identities must never share
        # one. A shared label means one of two things, and which one it is turns
        # on the lifespan:
        #
        #   * the same lifespan - one composer written two ways. "Franz Schubert
        #     (1797 - 1828)" and "Franz Peter Schubert (1797 - 1828)" both reduce
        #     to "Schubert F", so the tables disagree about how the composer is
        #     named. The fix is to keep a single identity.
        #   * different lifespans - two different people. Johann Christian Bach
        #     (1735 - 1782) and Johann Christoph Bach (1642 - 1703) both reduce to
        #     "Bach JC", and no lookup can tell them apart. They must be given
        #     abbreviations that differ.
        #
        # Either way the configuration cannot be used as written, because a name
        # in an album title would no longer say which composer it means.
        owners: dict[str, list[str]] = {}
        for identity in self.labelled_composers():
            owners.setdefault(self.label_for_identity(identity), []).append(identity)
        for label, identities in owners.items():
            if len(identities) < 2:
                continue
            listed = ", ".join(repr(identity) for identity in sorted(identities))
            lifespans = {split_identity(identity)[1] for identity in identities}
            if len(lifespans) == 1:
                raise ValueError(
                    f"Configured composers share the abbreviation {label!r} and the "
                    f"lifespan {lifespans.pop()!r}: {listed}. This is one composer "
                    "written two ways, so keep a single identity."
                )
            raise ValueError(
                f"Configured composers share the abbreviation {label!r} but not a "
                f"lifespan: {listed}. These are different people, so declare a "
                "distinguishing abbreviation in composer_abbreviations."
            )

    @cached_property
    def _non_music_patterns(self) -> tuple[re.Pattern[str], ...]:
        return tuple(re.compile(pattern, re.IGNORECASE) for pattern in self.non_music_titles)

    @cached_property
    def _ensemble_patterns(self) -> tuple[re.Pattern[str], ...]:
        return tuple(re.compile(pattern) for pattern in self.ensemble_name_patterns)

    @cached_property
    def _sorted_surname_particles(self) -> tuple[list[str], ...]:
        return tuple(
            particle.split(" ")
            for particle in sorted(
                self.surname_particles, key=lambda item: len(item.split()), reverse=True
            )
        )

    @cached_property
    def _italian_plural_forms(self) -> frozenset[str]:
        forms: set[str] = set()
        for singular in self.italian_plurals:
            candidate = self._italian_singular(singular)
            if candidate is not None:
                forms.add(candidate.lower())
        return frozenset(forms)

    @cached_property
    def _type_plurals_cache(self) -> dict[str, tuple[str, ...]]:
        return {}

    @cached_property
    def _refused_medium_terms(self) -> frozenset[str]:
        return frozenset(term.lower() for term in self.medium_terms_refused)

    @cached_property
    def _medium_scopes_lower(self) -> Mapping[str, frozenset[str]]:
        return MappingProxyType(
            {declared.lower(): instruments for declared, instruments in self.medium_scopes.items()}
        )

    @cached_property
    def _scoring_cache(self) -> dict[str, tuple[ScoringPart, ...] | ScoringError]:
        return {}

    def is_ensemble_name(self, name: str) -> bool:
        return any(pattern.search(name) is not None for pattern in self._ensemble_patterns)

    def parse_scoring(self, instrumentation: str) -> tuple[ScoringPart, ...]:
        cached = self._scoring_cache.get(instrumentation)
        if cached is not None:
            if isinstance(cached, ScoringError):
                raise cached
            return cached
        try:
            parts = parse_instrumentation(
                instrumentation,
                kinds=self.scoring_kinds,
                aliases=self.scoring_aliases,
                keyboard_atoms=self.keyboard_atoms,
                choir_atoms=self.choir_atoms,
            )
        except ScoringError as error:
            self._scoring_cache[instrumentation] = error
            raise
        self._scoring_cache[instrumentation] = parts
        return parts

    def is_non_music_title(self, title: str) -> bool:
        """Whether a track title names something other than a musical work.

        Applause is filed as its own track on a live recording, sometimes as
        "Tuning and Applause". Such a track is real and is still checked, but it
        is not part of the programme an album title lists, so the album program
        and expected-name derivation leave it out.
        """
        stripped = title.strip()
        return any(pattern.match(stripped) is not None for pattern in self._non_music_patterns)

    def composer_label(self, person: Person) -> str:
        """Display abbreviation for a composer used in album/program names.

        A declared abbreviation wins; otherwise the user's abbreviation
        function decides. The person identity (with lifespan) is the key, so
        two different composers sharing a name are never conflated.
        """
        declared = self.composer_abbreviations.get(person.identity)
        if declared is not None:
            return declared
        return self.abbreviate_composer(person)

    def labelled_composers(self) -> tuple[str, ...]:
        """Every configured composer identity that has a label.

        Both configuration tables are keyed by identity, so an identity used in
        only one of them is still a composer the tool knows. Sentinels are left
        out: "Various Artists" names no person and is never abbreviated.
        """
        return tuple(
            identity
            for identity in dict.fromkeys((*self.catalogues, *self.composer_abbreviations))
            if identity not in self.non_person_composers
        )

    @cached_property
    def _identity_index(self) -> tuple[Mapping[str, str], Mapping[tuple[str, str], str]]:
        """Lookups over the configured composers, by label and by person.

        Every credit is compared against the configuration, so the two indexes a
        comparison needs are built once per policy rather than once per track.
        The policy is frozen, but the cache lives in ``__dict__``, which is
        invisible to equality and hashing.
        """
        by_label: dict[str, str] = {}
        by_person: dict[tuple[str, str], str] = {}
        for identity in self.labelled_composers():
            by_label[self.label_for_identity(identity)] = identity
            person = self.person_for_identity(identity)
            by_person[(split_identity(identity)[1], person.family)] = identity
        return MappingProxyType(by_label), MappingProxyType(by_person)

    def person_for_identity(self, identity: str) -> Person:
        """Parse a configured identity into the person it names.

        The lifespan is stripped first so only the name grammar is applied, which
        is the same treatment a credit from a tag gets. The ``identity`` keeps the
        lifespan, because that is the key both configuration tables use.
        """
        name, _ = split_identity(identity)
        return _person(identity, name, self)

    def label_for_identity(self, identity: str) -> str:
        """The label a configured identity is filed under.

        This is :meth:`composer_label` for an identity rather than a parsed
        person, so it can be applied to configuration keys before any tag is
        read. A declared abbreviation wins, exactly as it does for a person.
        """
        declared = self.composer_abbreviations.get(identity)
        if declared is not None:
            return declared
        return self.abbreviate_composer(self.person_for_identity(identity))

    def type_plurals(self, type_name: str) -> tuple[str, ...]:
        """Every plural an album title may use when it counts works of one type.

        A type is counted one of two ways, and both are legal, so both are
        returned rather than one being chosen. Most types take a plain English
        "s": "Piano Concerto" gives "Piano Concertos". A few are Italian words,
        and there the library uses the Italian ending instead or as well —
        "Concerti", "Concerti Grossi", "Intermezzi", "Divertimenti". With one
        accepted form the audit would flag a name the library writes both ways.

        A compound type pluralises every word that names a type: "Prelude and
        Fugue" gives "Preludes and Fugues". The joining word is never touched.

        Case and interior capitals are preserved: "Étude" gives "Études", not
        "Études" with the accent stripped, and a word that already looks plural
        is passed through rather than pluralised twice.
        """
        if not type_name:
            return ()
        cached = self._type_plurals_cache.get(type_name)
        if cached is not None:
            return cached
        parts = type_name.split(" and ") if " and " in type_name else [type_name]
        english = " and ".join(self._plural_word(part) for part in parts)
        forms = [english]
        italian_parts = [self._italian_plural(part) for part in parts]
        if all(part is not None for part in italian_parts):
            italian = " and ".join(italian_parts)  # type: ignore[arg-type]
            if italian not in forms:
                forms.append(italian)
        result = tuple(forms)
        self._type_plurals_cache[type_name] = result
        return result

    def _is_plural(self, word: str) -> bool:
        """Whether a word already looks like a plural this module produces.

        A word is only recognised as plural when it ends the way this module
        forms a plural, or when it is a plural of a declared Italian word. A
        singular is never mistaken for one: "Sonata" and "Sinfonia" end in "a"
        but are singulars that take a plural, and "Mass" ends in "s" without
        being one.
        """
        lowered = word.lower()
        # The Italian plural of a declared word: Concerti, Intermezzi, Sonate.
        if lowered in self._italian_plural_forms:
            return True
        # English plurals of a type: -s, -es, -ies. A word that is itself a
        # declared singular is not a plural, however it ends.
        if lowered in self.italian_plurals or lowered in self.plural_loanwords:
            return False
        if lowered.endswith("ies"):
            return True
        if lowered.endswith(("ches", "shes", "xes", "zes", "sses")):
            return True
        if lowered.endswith("s"):
            # "Bass" is a singular that ends in "s"; nothing in this repertoire
            # is a plural without also being one of the forms above.
            return not lowered.endswith("ss")
        return False

    def _italian_singular(self, word: str) -> str | None:
        """The Italian plural of a singular, used to recognise a plural word."""
        lowered = word.lower()
        if lowered in self.plural_loanwords:
            return None
        if lowered.endswith("o") or lowered.endswith("e"):
            return word[:-1] + "i"
        if lowered.endswith("a"):
            return word[:-1] + "e"
        return None

    def _plural_word(self, word: str) -> str:
        """Pluralise one word of a type name the English way.

        A word that is already plural is left alone. The type name is derived
        from a label that may already be plural ("Inventions and Sinfonias"),
        and pluralising that again would produce a form nothing writes.
        """
        if self._is_plural(word):
            return word
        lowered = word.lower()
        if lowered.endswith(("x", "z", "ch", "sh", "ss")):
            return word + "es"
        if lowered.endswith("y") and len(word) > 1 and word[-2].lower() not in "aeiou":
            return word[:-1] + "ies"
        return word + "s"

    def _italian_plural(self, word: str) -> str | None:
        """The Italian plural of one word, or None when it has none.

        Only a declared word inflects, and the ending it takes depends on the
        ending it has: -o and -e become -i, -a becomes -e. A word that is
        already plural, or is an English loanword, has no Italian form.
        """
        lowered = word.lower()
        if lowered in self.plural_loanwords or self._is_plural(word):
            return None
        if lowered not in self.italian_plurals:
            return None
        return self._italian_singular(word)

    def collection_markers(self, name: str) -> tuple[str, ...] | None:
        """The texts the works of a declared collection carry, or None.

        The user's fourth form titles a complete set by the set's own name
        rather than by listing it, and the library does this with names that are
        not in the labels: a disc of the Orgelbüchlein chorales is titled
        "Little Organ Book" while the labels say "Das Orgel-Büchlein". A name
        that only ever appears in a title cannot be derived, so it is declared,
        and each declaration says which text the works of that collection carry.

        Returning the markers rather than a verdict keeps the declaration about
        the collection and the check about the works: the caller knows which
        works are being judged and can ask each of them in turn.
        """
        folded = name.strip().lower()
        if not folded:
            return None
        for (declared, _), markers in self.collections.items():
            if declared.lower() == folded:
                return markers
        return None

    def collection_matches(self, name: str, texts: Sequence[str]) -> bool:
        """Whether ``name`` may stand for a collection those works come from.

        True when the name is declared and every text mentions the collection
        it is carried under. The check is two-sided on purpose: it accepts
        "Little Organ Book" for a disc of Orgelbüchlein chorales and refuses it
        for a disc of anything else.
        """
        markers = self.collection_markers(name)
        if markers is None:
            return False
        return bool(texts) and all(
            any(_mentions(text, marker) for marker in markers) for text in texts
        )

    def medium_matches(self, name: str, groupings: Sequence[str]) -> bool:
        """Whether a medium term may stand for a whole programme.

        The user's third form gathers a stack of works under one term naming
        what they are played on: "Piano Works", "Lute Works", "Orchestral
        Works". The term is checked against the groupings the tracks carry,
        which the library already records — a disc of piano works is grouped as
        "Sonata (Piano)", "Intermezzo (Piano)" and so on — so the term is not
        believed on its own account.

        The term is a legal name when it covers every work and covers nothing
        else: at least one work must be grouped for the named medium, and no
        work may be grouped for an instrument outside it. A disc that is half
        piano and half orchestra is not "Piano Works", and a disc of nothing but
        orchestral music is not "Piano Works" either.

        A term that names a range of media rather than one is refused, because
        nothing about the groupings can confirm it.
        """
        medium = self._medium_of(name)
        if medium is None:
            return False
        scope = self._medium_scopes_lower.get(medium.lower())
        if scope is None or not groupings:
            return False
        matched = 0
        for grouping in groupings:
            instrument = self._grouping_instrument(grouping)
            if instrument is None:
                return False
            if not self._covers(scope, instrument):
                return False
            matched += 1
        return matched > 0

    def _medium_of(self, name: str) -> str | None:
        """The medium a term names, or None when it names none.

        The term is a medium plus a head noun — "Piano Works", "Lute Music" —
        and the head noun is what makes it a name for a whole programme rather
        than a word on its own. A term that names no medium through this shape
        is not a medium term, and a term naming a range of media is refused
        here rather than left to fail the per-work check for a vaguer reason.
        """
        match = _MEDIUM_PATTERN.fullmatch(name.strip())
        if match is None:
            return None
        medium = match[1].strip()
        if medium.lower() in self._refused_medium_terms:
            return None
        return medium

    def _grouping_instrument(self, grouping: str) -> str | None:
        """The instrumentation a grouping names, or None when it names none."""
        match = _GROUPING_INSTRUMENT.fullmatch(grouping)
        return match[1].strip() if match is not None else None

    def _covers(self, scope: frozenset[str], instrumentation: str) -> bool:
        """Whether a medium covers a work scored for those forces.

        A work scored for the medium alone is covered, and so is one scored for
        the medium alongside others: an orchestra plays a cello concerto, so
        "Orchestral Works" covers the works grouped "Cello and Orchestra". The
        forces are parsed with the same parser a tag goes through, so the atoms
        compared here are canonical and a misspelling in a tag cannot smuggle a
        work into a medium it does not belong to.

        Forces that are not instruments at all — voices, a chorus — are not
        covered by an instrument medium, so a vocal work is not a piano work
        however the rest of the disc reads.
        """
        if instrumentation in scope:
            return True
        try:
            parts = self.parse_scoring(instrumentation)
        except ScoringError:
            # A grouping the parser refuses names no medium that can be checked,
            # so nothing is claimed about it and the term is not accepted.
            return False
        return any(part.atom in scope for part in parts)

    def series_matches(self, name: str) -> str | None:
        """The declared release series a title's series part names, if any.

        The user's second form titles an album as one volume of a publisher's
        complete edition. The series name is branding, so it is declared rather
        than derived; this returns the declared name that was matched so the
        caller can act on it, or None when the title is not such a volume.
        """
        lowered = name.strip().lower()
        if not lowered:
            return None
        for series in self.release_series:
            if series.lower() == lowered:
                return series
        return None

    def type_matches_plural(self, type_name: str, phrase: str) -> bool:
        """Whether ``phrase`` is a legal count term for works of ``type_name``.

        The check is deliberately about the *type*, not the exact wording. A
        title may name the type more loosely than the per-track label does, and
        the library does:

        * ``"Keyboard Concertos"`` counts works whose label says ``"Piano
          Concerto"`` — the same type under the name of its keyboard.
        * ``"Favourite Concertos"`` counts plain concertos, with a qualifier the
          library added because it is a selling point.
        * ``"Trios for Violin, Cello and Keyboard"`` counts ``"Trio Sonata"``s,
          naming the forces instead of the type.
        * ``"Sonatas for Viola da Gamba and Harpsichord"`` keeps the forces that
          the label also carries.

        So a phrase matches when it contains the type's plural, or the type
        contains the phrase once the phrase's own detail is removed. An
        unrecognised word in front of the type is a qualifier and is allowed;
        what is not allowed is a phrase that never mentions the type at all.
        """
        if not type_name or not phrase:
            return False
        # The phrase may carry a catalogue ("Concerti à cinque Op.9") or a
        # source ("Pieces from Op.76"). Neither names the type, so they go.
        text = _PLURAL_TAIL.sub("", phrase).strip(" ,;")
        if not text:
            return False
        lowered = text.lower()
        for form in self.type_plurals(type_name):
            folded = form.lower()
            if lowered == folded or folded in lowered:
                return True
        # The type under another name: "Keyboard Concertos" counts works the
        # label files as "Piano Concerto", and the library is free to name the
        # instrument family rather than the instrument. The type's own words are
        # what must survive, so the last word of the type is looked for in the
        # phrase in either form.
        words = type_name.split()
        if words:
            last = words[-1].lower()
            for form in self.type_plurals(words[-1]):
                if form.lower() in lowered:
                    return True
            # The forces a label keeps ("Sonatas for Viola da Gamba and
            # Harpsichord") are part of the type when the label carries them.
            if last in lowered:
                return True
        return False


# ---------------------------------------------------------------------------
# Composer lifespans
#
# Every composer is identified by "Name (lifespan)". The lifespan is a strict
# grammar, not free text: two four-digit years joined by " - ", with one space
# on each side of the hyphen. The hyphen is ASCII and nothing else: an en dash
# or em dash is a different character and is rejected, because it cannot be
# distinguished from a dash inside a surname when a tag is read back.
#
# These forms are allowed:
#
#     1685 - 1750         plain
#     ca.1525 - 1594      approximate birth
#     1775 - ca.1831      approximate death
#     ca.1664 - ca.1721   both approximate
#     1738 - after 1769   known birth, death only bounded
#     1497? - before 1573 birth uncertain, death only bounded
#     1575 - ?            death unknown
#     ? - 1478            birth unknown
#     1955 - t            still living (t is the space the separator ends with)
#
# The separator is always " - ", one space each side. A living composer leaves
# the end empty, so the text ends with that space: "1955 - " and not "1955 -".
# The trailing space is part of the separator, not padding, which is why it is
# required and why "1955 -" is reported rather than quietly accepted.
#
# An uncertain date carries its marker with the year: on the year as "ca." or a
# trailing "?", or alone as "?". A death may instead be bounded, "after YYYY" or
# "before YYYY". Nothing else is accepted: two spellings of one composer mean the
# data does not say which one the person is, and that must be reported rather than
# silently unified.
# ---------------------------------------------------------------------------

# A single date: an optional "ca." marker, an optional trailing "?" on the year,
# or a bare "?" for a wholly unknown date.
_LIFESPAN_DATE = r"(?:ca\.)?(?:[0-9]{4}\?|[0-9]{4}|\?)"
# A death date may be given as a year or as a bound. An empty end means the
# composer's death is not recorded, so the tag has nothing to say about it.
_LIFESPAN_END = rf"(?:(?:{_LIFESPAN_DATE})|after (?:{_LIFESPAN_DATE})|before (?:{_LIFESPAN_DATE})|)"
_LIFESPAN = re.compile(rf"^{_LIFESPAN_DATE} - {_LIFESPAN_END}$")


def parse_lifespan(text: str) -> tuple[str, str]:
    """Parse a composer lifespan, returning its two written end dates.

    The text is returned exactly as written, so a caller reports what the tag
    says rather than a normalised guess. ``ParseError`` with code
    ``invalid_lifespan`` is raised when the text does not match the grammar.
    """
    if not _LIFESPAN.fullmatch(text):
        raise ParseError(
            "invalid_lifespan",
            "A lifespan must be two four-digit years joined by ' - ' "
            f"(one space each side, ASCII hyphen), got {text!r}. " + _lifespan_fault(text),
        )
    return tuple(text.split(" - ", 1))  # type: ignore[return-value]


# The faults a lifespan can have, each paired with the text that shows it. They
# are checked in order and the first one that matches is reported, so the message
# names the mistake the tag actually makes rather than restating the whole
# grammar at it. The faults that identify a wrong character or a wrong date come
# before the spacing test, because "1750 - circa 1798-1809" has a spacing fault
# too, and naming that one would hide the two things actually wrong with it. The
# list is read in full only when nothing matches and the text has no reading at
# all.
_LIFESPAN_FAULTS: tuple[tuple[str, str], ...] = (
    (
        "The hyphen must be ASCII, not an en dash or an em dash",
        r"[\u2010\u2011\u2012\u2013\u2014\u2015\u2212]",
    ),
    (
        "A year is four digits, or '?' when the date is unknown",
        r"(?<![0-9])[0-9]{1,3}(?![0-9])|[0-9]{5,}",
    ),
    (
        "An approximate year is written 'ca.' and not 'c.' or 'circa'",
        r"\bc\.|\bcirca\b|\bca\b(?!\.)",
    ),
    (
        "A death is bounded with 'after' or 'before', not a second year",
        r"after\s+[0-9]{4}\s*-\s*[0-9]{4}|[0-9]{4}\s*-\s*[0-9]{4}\s*-\s*[0-9]{4}",
    ),
    (
        "An uncertain year carries one marker, 'ca.' or '?', not both",
        r"\bor\b|ca\.[0-9]{4}\?|[0-9]{4}\?\?",
    ),
    (
        "A living composer leaves the death empty, so the separator still ends with its space",
        r"-$",
    ),
    (
        "The separator is ' - ' with one space on each side",
        r"(?:-[^ ]|[^ ]-|^\s|\s{2,})",
    ),
    (
        "The two years must be joined by a hyphen",
        r"^(?!.*-).*$",
    ),
)


def _lifespan_fault(text: str) -> str:
    """Name the mistake a rejected lifespan makes, for the error message.

    A lifespan that does not parse is not one fault but several: the separator
    may be wrong, a year may be malformed, or the death may be written in a form
    the grammar has no reading for. Reporting which one it is lets the tag be
    fixed without re-reading the grammar, and keeps a missing space from reading
    like a wrong year.
    """
    for message, pattern in _LIFESPAN_FAULTS:
        if re.search(pattern, text):
            return message + "."
    return "It does not match any accepted form."


def _check_annotation(text: str, original: str) -> None:
    """Validate the parenthesised annotation on a name.

    A lifespan is made of years, so content without a single digit cannot be a
    misspelled one: "(Producer)" is a different kind of annotation, not a
    malformed date, and reporting it as a broken lifespan would send the reader
    looking for a year that was never there.
    """
    if _HAS_DIGIT.search(text):
        parse_lifespan(text)
        return
    raise ParseError("unsupported_person_name", f"Unsupported name annotation: {original!r}")


def _person(identity: str, name: str, policy: Policy) -> Person:
    """Split a bare "Given Family" name into the parts a ``Person`` records.

    ``identity`` is the credit exactly as written and is what the ``Person``
    reports back: it is the key into the catalogue and abbreviation tables, so it
    must keep the lifespan. ``name`` is that same credit with the lifespan and
    any sentinel already removed, and is what the name grammar is applied to.
    """
    name = policy.name_exceptions.get(name, name)
    words = name.split(" ")
    if any(not word for word in words):
        raise ParseError("invalid_person_name", f"Empty name component: {identity!r}")
    if words[0] in policy.name_titles:
        words = words[1:]
    if not words:
        raise ParseError("invalid_person_name", "Missing name after title.")
    # Longest particle first, so "van der" is preferred over "van" and the family
    # of "Vincent van der Roost" is "van der Roost" rather than "der Roost".
    for parts in policy._sorted_surname_particles:
        if len(words) > len(parts) and words[-len(parts) - 1 : -1] == parts:
            return Person(
                identity, " ".join(words[-len(parts) - 1 :]), tuple(words[: -len(parts) - 1])
            )
    return Person(identity, words[-1], tuple(words[:-1]))


def _split_sentinels(name: str, policy: Policy) -> Person | None:
    """Resolve a value that names something other than a person.

    "(audiences)" is spelled like an annotation but names a body of people, so it
    is resolved before the general sentinel list to keep its own family. The
    remaining sentinels are the ones the policy declares complete in themselves.
    """
    if name == "(audiences)":
        return Person(name, "audiences", ())
    if name in policy.non_person_composers:
        return Person(name, name, ())
    return None


def _reject_stray_whitespace(name: str) -> None:
    if name != name.strip():
        raise ParseError(
            "invalid_person_name",
            f"Leading or trailing whitespace in the name field: {name!r}",
        )


def parse_person(name: str, policy: Policy) -> Person:
    """Parse a credited person: a performer, an arranger, a conductor.

    Performers are never filed with lifespans, so a bare "Herbert von Karajan" is
    complete. When a performer *is* annotated with parentheses, the annotation is
    held to the same grammar as a composer's lifespan rather than being discarded,
    so a mistake in a joint credit is still reported. Use :func:`parse_composer`
    for the composer field, which must carry a lifespan.
    """
    sentinel = _split_sentinels(name, policy)
    if sentinel is not None:
        return sentinel
    _reject_stray_whitespace(name)
    lifespan = _IDENTITY_PARENS.fullmatch(name)
    if lifespan is not None:
        _check_annotation(lifespan[2], name)
        return _person(name, lifespan[1], policy)
    if "(" in name or ")" in name:
        raise ParseError("unsupported_person_name", f"Unsupported name annotation: {name!r}")
    return _person(name, name, policy)


def parse_composer(name: str, policy: Policy) -> Person:
    """Parse the composer field, where a lifespan is mandatory.

    Every composer is identified by "Name (lifespan)", and the lifespan is the
    part of the identity that tells two composers of the same name apart. A value
    without one is not a composer the tool can identify, so it is reported as
    ``missing_lifespan`` instead of being accepted as a bare surname.
    """
    sentinel = _split_sentinels(name, policy)
    if sentinel is not None:
        return sentinel
    _reject_stray_whitespace(name)
    lifespan = _IDENTITY_PARENS.fullmatch(name)
    if lifespan is None:
        if "(" in name or ")" in name:
            raise ParseError("unsupported_person_name", f"Unsupported name annotation: {name!r}")
        raise ParseError(
            "missing_lifespan",
            f"The composer must carry a lifespan in parentheses: {name!r}",
        )
    _check_annotation(lifespan[2], name)
    return _person(name, lifespan[1], policy)


def composer_identity_conflict(person: Person, policy: Policy) -> tuple[str, str] | None:
    """Compare a parsed composer credit against the configured composers.

    The configuration holds one identity per composer, and a credit that is not
    one of those identities is still checked here. A credit the tool does not
    know is not automatically wrong - the library may name a composer the
    configuration has never heard of - but a credit that folds onto a configured
    composer is, because the composer field then says two things at once.

    Two readings matter, and they are told apart by the label:

    ``"label"``
        The credit abbreviates to a label a configured composer already owns.
        "Franz Schubert (1797 - 1828)" drops "Peter", so it abbreviates to
        "Schubert F" - the label of "Franz Peter Schubert (1797 - 1828)". Both
        credits claim the same abbreviation, so the configuration cannot say
        which spelling the library meant.

    ``"spelling"``
        The credit carries a configured composer's lifespan and family name but
        spells the name differently. A typo gives "Frazz Peter Schubert
        (1797 - 1828)": the same person by lifespan and surname, written in a
        way the configuration does not know. The label differs here, so the
        abbreviation test alone would miss it.

    The lifespan is what makes the second reading safe. Nothing but a match on
    the exact lifespan text and the family name is called a spelling of a
    configured composer, so a genuinely different composer sharing a surname is
    left alone to be configured in its own right.
    """
    identity = person.identity
    if identity in policy.non_person_composers:
        return None
    if identity in policy.catalogues or identity in policy.composer_abbreviations:
        return None
    by_label, by_person = policy._identity_index
    configured = by_label.get(policy.composer_label(person))
    if configured is not None:
        return (configured, "label")
    configured = by_person.get((split_identity(identity)[1], person.family))
    if configured is not None:
        return (configured, "spelling")
    return None


@dataclass(frozen=True)
class Movement:
    """One movement named inside a single track's title.

    A movement is normally one track, but a short work is often issued with all
    its movements on one track, and the title then names each of them::

        Concerto in B-flat Major, Op.5 No.1 - 1. Allegro - 2. Adagio - 3. Allegro

    A movement may itself be divided, and that is written with a letter::

        Partita for Solo Violin No.1 in B Minor, BWV 1002 - 1a. Allemanda

    ``number`` is the movement as written, ``1`` in both examples. ``part`` is
    the letter of a divided movement, ``None`` when the movement is whole. A
    divided movement says nothing about where the next one starts, which is what
    ``continues`` records: a title ending in "-" is a division that runs on into
    the part after it, so "5a. Polonaise -" flows into "5b. Double" while
    "4a. Menuet -" on its own means the division did not end.
    """

    number: int | None
    title: str
    part: str | None = None
    continues: bool = False
    annotations: Mapping[str, Any] | None = None
    trace: tuple[AnnotationResult, ...] = ()


@dataclass(frozen=True)
class Title:
    original: str
    work: str
    movement_number: int | None = None
    movement_title: str | None = None
    # Annotations attached to the movement rather than the work. A song cycle
    # with several poets marks the poet per song ("... - 8. Der Atlas 'Ich
    # unglückselger Atlas' (librettist: Heinrich Heine)"), because no single
    # author covers the cycle. Fields mirror the work-level annotation set but
    # are scoped to this movement only.
    movement_annotations: Mapping[str, Any] | None = None
    movement_trace: tuple[AnnotationResult, ...] = ()
    # Every movement the title names, in the order written. One track usually
    # carries one movement, so this holds a single entry; a short work issued on
    # one track holds all of them. When the title names no movement at all this
    # is empty, and ``movement_number`` is None for the same reason.
    movements: tuple[Movement, ...] = ()


def top_level_positions(text: str, separator: str) -> tuple[int, ...]:
    depth = 0
    positions: list[int] = []
    for position, character in enumerate(text):
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        if depth < 0:
            raise ParseError("unbalanced_parentheses", f"Unbalanced parentheses: {text!r}")
        if depth == 0 and text.startswith(separator, position):
            positions.append(position)
    if depth:
        raise ParseError("unbalanced_parentheses", f"Unbalanced parentheses: {text!r}")
    return tuple(positions)


_CATALOGUE_QUALIFIER = re.compile(r"([^()]*?) \(([^()]*)\)$")


def catalogue_note(item: str) -> tuple[str, str | None]:
    """Split a catalogue item into its number and an optional qualifier.

    ``D.965a (formerly D.957 No.14)`` is the number ``D.965a`` plus a
    cross-reference. The qualifier is not part of the number: the same song is
    filed as plain ``D.965a`` elsewhere, and both must be recognised as one
    work. Only a trailing parenthetical is treated this way, so a number that
    legitimately contains parentheses is left whole.
    """
    match = _CATALOGUE_QUALIFIER.fullmatch(item)
    if match is None:
        return item, None
    core = match[1].strip()
    return (core, match[2].strip()) if core else (item, None)


def catalogue_items(text: str, prefixes: Sequence[str]) -> tuple[str, ...] | None:
    """Split a catalogue suffix into its individual numbers, or None.

    Returns None when any item is not a catalogue number, which is how the
    caller learns that the cut was not a catalogue cut at all.
    """
    items: list[str] = []
    for raw in text.split("; "):
        core, _ = catalogue_note(raw)
        if not any(core.startswith(prefix) and len(core) > len(prefix) for prefix in prefixes):
            return None
        items.append(core)
    return tuple(items)


def extract_catalogues(text: str, prefixes: Sequence[str]) -> tuple[str, tuple[str, ...]]:
    candidates = []
    for position in top_level_positions(text, ", "):
        items = catalogue_items(text[position + 2 :], prefixes)
        if items is not None:
            candidates.append((text[:position], items))
    if len(candidates) > 1:
        raise ParseError("ambiguous_catalogues", f"Multiple catalogue cuts: {text!r}")
    return candidates[0] if candidates else (text, ())


def _movement_annotations(
    movement_title: str,
) -> tuple[str, Mapping[str, Any] | None, tuple[AnnotationResult, ...]]:
    """Strip recognized annotations from a movement title.

    A song cycle with several poets marks the poet on each song rather than on
    the cycle, because no single author covers it::

        Schwanengesang, D.957 - 8. Der Atlas 'Ich unglückselger Atlas' (librettist: Heinrich Heine)

    These annotations describe the movement, not the work, so they are kept
    separately and never folded into the work's own fields. Only annotations the
    registry recognizes are removed; anything else (a voice label like ``(S)``,
    a tempo remark like ``(quasi andantino)``) is part of the movement's name and
    is left exactly as written.
    """
    body, fields, trace_entries = strip_annotations(movement_title)
    if not fields or set(fields) == {"is_excerpt"} and not fields["is_excerpt"]:
        return movement_title, None, ()
    trace = tuple(
        AnnotationResult(
            AnnotationCandidate(entry["candidate"]["content"], entry["candidate"]["label"]),
            entry["outcome"],
            entry.get("detail", ""),
        )
        for entry in trace_entries
    )
    return body, fields, trace


def parse_title(text: str, prefixes: Sequence[str] = ()) -> Title:
    """Split a track title into its work and the movements it names.

    A track normally holds one movement, and the title marks it with
    ``" - N. "``. Two further forms are real and are parsed here rather than
    rejected:

    *A short work issued on one track.* The title names every movement::

        Concerto in B-flat Major, Op.5 No.1 - 1. Allegro - 2. Adagio - 3. Allegro

    The movements of one work form a run that climbs by one. A title whose
    numbers do not climb is not one work's movements but a mis-tagged title, and
    is reported, because then the title claims two different structures at once.

    *A divided movement.* The movement carries a letter after its number::

        Partita for Solo Violin No.1 in B Minor, BWV 1002 - 1a. Allemanda

    The letter divides the movement, so the movement number stays the same across
    the parts. A divided movement is the smallest unit a track can hold, so it
    never splits further; the number and the letter are both part of its identity.

    A title ending in ``-`` is a division that runs on into the next part, which
    is how "5a. Polonaise -" and "5b. Double" are tied together.
    """
    movements = _movements(text)
    if movements:
        return _title_with_movements(text, movements)
    candidates = []
    for position in top_level_positions(text, " - "):
        work = text[:position]
        if " - " not in work and extract_catalogues(work, prefixes)[1]:
            candidates.append(Title(text, work, None, text[position + 3 :].strip()))
    if len(candidates) > 1:
        raise ParseError("ambiguous_movement", f"Multiple movement cuts: {text!r}")
    return candidates[0] if candidates else Title(text, text)


# A movement marker: the separator, the number, an optional dividing letter, and
# the dot. The space after the dot is optional because "4b.Trio I" is written
# that way in real tags: a missing space is a typographic slip, not a different
# structure, so it does not change the reading.
_MOVEMENT_MARKER = re.compile(r" - ([+-]?[0-9]+)([a-z])?\. ?")
# A division named by its letter alone, with no number in front: " - a. Passacaglia".
# The letter says which part of the movement this is, but not which movement,
# and the number cannot be recovered from the title. It is recognized so the
# letter does not end up inside the movement's name.
_DIVISION_MARKER = re.compile(r" - ([a-z])\. ?")


def _movements(text: str) -> tuple[Movement, ...]:
    """Every movement the title names, or an empty tuple when it names none.

    Raises ``ambiguous_movement`` when the numbers do not form one work's run,
    because the title then describes a structure that cannot exist: two
    movements of one work always climb by one from the first.
    """
    markers = tuple(_MOVEMENT_MARKER.finditer(text))
    if not markers:
        return _divisions_without_numbers(text)
    movements: list[Movement] = []
    for index, marker in enumerate(markers):
        start = marker.end()
        end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        body = text[start:end]
        # A body that ends in a separator means this division runs on into what
        # follows it: "5a. Polonaise -" flows into "5b. Double", whether that
        # part is named in this title or sits on the next track. The separator
        # itself belongs to the next marker, so it is removed from the name.
        continues = body.endswith("-")
        if continues:
            body = body[:-1]
        movement_title, annotations, trace = _movement_annotations(body.strip())
        movements.append(
            Movement(
                int(marker[1]),
                movement_title,
                marker[2] or None,
                continues,
                annotations,
                trace,
            )
        )
    problem = _movement_fault(movements)
    if problem is not None:
        raise ParseError(
            "ambiguous_movement",
            f"{problem} in {text!r}.",
        )
    return tuple(movements)


def _divisions_without_numbers(text: str) -> tuple[Movement, ...]:
    """Read a title that divides a movement but never gives its number.

    A set of variations is written with the divisions alone::

        12 Variations on the French Song 'Ah, vous dirai-je maman', K.265
        - a. Thema - b. Variation 1

    The letters run from "a" and are the work's own numbering, so they are read
    as divisions of one movement. The movement number is unknown here: the title
    never says which movement of the work this is, and inventing one would claim
    knowledge the tag does not have. What the letters do say - which part this
    is, and whether it runs on - is kept, because that is written down.

    A title is only read this way when the letters form a run from "a". Anything
    else is left alone for the caller's other readings, so a title that merely
    has " - a. " in it is not mistaken for a numbered structure.
    """
    markers = tuple(_DIVISION_MARKER.finditer(text))
    if not markers:
        return ()
    movements: list[Movement] = []
    for index, marker in enumerate(markers):
        start = marker.end()
        end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        body = text[start:end]
        continues = body.endswith("-")
        if continues:
            body = body[:-1]
        movement_title, annotations, trace = _movement_annotations(body.strip())
        movements.append(Movement(None, movement_title, marker[1], continues, annotations, trace))
    letters = [movement.part for movement in movements]
    if letters != [chr(ord("a") + index) for index in range(len(letters))]:
        return ()
    return tuple(movements)


def _movement_fault(movements: Sequence[Movement]) -> str | None:
    """What is wrong with these movements, or None when nothing is.

    Judged as one title's own claims, so the run may start anywhere: a track can
    hold movement five of a work and say nothing about movements one to four.
    """
    return movement_fault(tuple((movement.number, movement.part) for movement in movements))


def movement_duplicate_fault(
    claims: Sequence[tuple[int | None, str | None]],
) -> str | None:
    """Two claims that cannot be told apart, or None when they all can be.

    A claim is one movement as a track states it: its number and, when the
    movement is divided, the letter of the part. Dividing a movement is not the
    same as repeating it, so a number claimed several times is only wrong when
    the claims cannot be told apart:

    * the same number twice with no letter - two movements claiming one place;
    * the same letter twice - one part named twice.

    Distinct letters under one number are exactly what dividing means, so
    "4a. Tema" and "4b. Variation 1" are two claims about movement four and both
    stand. The parts of a divided movement usually sit on separate tracks, which
    is why the claims are gathered from the whole work before they are judged.

    This is never relaxed. An excerpt says the work is incomplete, not that one
    of its movements may be named twice.
    """
    parts: dict[int, list[str | None]] = {}
    for number, part in claims:
        if number is None:
            continue
        parts.setdefault(number, []).append(part)
    for number, claimed in parts.items():
        if len(claimed) > 1 and any(part is None for part in claimed):
            return f"Movement {number} is named more than once without a division"
        if len(set(claimed)) != len(claimed):
            divisions = sorted(item for item in set(claimed) if item is not None)
            return f"Movement {number} repeats the same division {divisions!r}"
    return None


def movement_fault(
    claims: Sequence[tuple[int | None, str | None]], *, first: int | None = None
) -> str | None:
    """What is wrong with a work's movement claims, or None when nothing is.

    Judged over a whole work, so the claims are gathered from every track that
    holds part of it, and the run is required to climb by one from ``first``.
    That is what a work's movements do: a set that begins at movement three and
    never states movements one and two is a work the library does not have in
    full, which is exactly what ``first`` catches.

    Passing ``first=None`` drops that requirement, leaving only the climbing
    rule, for a caller reading one track on its own: a track may legitimately
    hold part of a work without holding its beginning.
    """
    problem = movement_duplicate_fault(claims)
    if problem is not None:
        return problem
    order = list(dict.fromkeys(number for number, _ in claims if number is not None))
    if any(b - a != 1 for a, b in zip(order, order[1:], strict=False)):
        return f"Movements must climb by one, got {order!r}"
    if first is not None and order and order[0] != first:
        return f"Movements start at {order[0]}, not at {first}"
    return None


def movement_claims(title: Title) -> tuple[tuple[int | None, str | None], ...]:
    """The movements a title claims, as ``(number, part)`` in the order written.

    A title that names no movement still claims one place: the one its flat
    ``movement_number`` records, or ``None`` when it records none. A title that
    lists several movements claims each of them, so a caller can gather a whole
    work's claims and judge them together with :func:`movement_fault`.
    """
    if not title.movements:
        return ((title.movement_number, None),)
    return tuple((movement.number, movement.part) for movement in title.movements)


def _title_with_movements(text: str, movements: Sequence[Movement]) -> Title:
    """Build a ``Title`` from the movements found in it.

    The first movement is also mirrored onto the flat ``movement_number`` and
    ``movement_title`` fields. A track holds one movement in the common case, and
    the flat fields are how the rest of the tool reads it, so mirroring keeps a
    single-movement title unchanged for its readers while a multi-movement title
    still exposes everything it names through ``movements``.
    """
    marker = _MOVEMENT_MARKER.search(text) or _DIVISION_MARKER.search(text)
    if marker is None:
        raise RuntimeError("Movements were read without a marker to anchor them.")
    work = text[: marker.start()].strip()
    first = movements[0]
    return Title(
        text,
        work,
        first.number,
        first.title,
        first.annotations,
        first.trace,
        tuple(movements),
    )


@dataclass(frozen=True)
class AnnotationCandidate:
    content: str
    label: str


@dataclass(frozen=True)
class AnnotationResult:
    candidate: AnnotationCandidate
    outcome: str  # 'applied', 'rejected', 'unmatched'
    detail: str = ""


@dataclass(frozen=True)
class Work:
    title: Title
    composer_prefix: str | None
    name: str
    label: str
    catalogues: tuple[str, ...]
    edition_key: str
    family: str
    is_excerpt: bool = False
    tonality: str | None = None
    nickname: str | None = None
    instrumentation: str | None = None
    text_author: str | None = None
    arrangement_source: str | None = None
    arranger: str | None = None
    version: str | None = None
    version_note: str | None = None
    edition: str | None = None
    source_note: str | None = None
    arrangement_target: str | None = None
    arrangement_mode: str | None = None
    arrangement_verb: str | None = None
    completed_by: str | None = None
    work_state: str | None = None
    translator: str | None = None
    translation_language: str | None = None
    work_number: int | None = None
    catalogue_notes: tuple[str, ...] = ()
    annotation_trace: tuple[AnnotationResult, ...] = ()
    # The generic type this work belongs to, with its identifying detail
    # removed: "Piano Sonata No.14 in C-sharp Minor" carries "Piano Sonata".
    # Album titles count works by this term, which is why it is part of the
    # work rather than recomputed by each check that needs it.
    type_name: str = ""


def parse_work(title: Title, composer: Person, policy: Policy) -> Work:
    prefixes = policy.catalogues.get(composer.identity)
    if prefixes is None:
        # A track that is not a musical work has no catalogue to configure:
        # applause is not "unconfigured", it has no catalogue number by nature.
        # Only a declared non-music title is exempt, so a real work whose
        # composer is missing from the table is still reported.
        if policy.is_non_music_title(title.original):
            prefixes = ()
        else:
            raise ParseError(
                "catalogue_config_missing",
                f"No catalogue configuration for {composer.identity!r}.",
            )
    body = title.work
    composer_label = None
    label, separator, remainder = body.partition(": ")
    if separator and label in (
        policy.composer_prefix(composer, False),
        policy.composer_prefix(composer, True),
    ):
        composer_label, body = label, remainder
    # Extract catalogues with trace
    trace: list[AnnotationResult] = []
    cat_candidates = []
    catalogue_notes: tuple[str, ...] = ()
    for position in top_level_positions(body, ", "):
        raw_items = tuple(body[position + 2 :].split("; "))
        items = catalogue_items(body[position + 2 :], prefixes)
        cand = AnnotationCandidate(body[position + 2 :], "catalogue_cut")
        if items is not None:
            notes = tuple(note for note in (catalogue_note(raw)[1] for raw in raw_items) if note)
            cat_candidates.append((body[:position], items, position, cand, notes))
            trace.append(
                AnnotationResult(cand, "applied", f"cut at position {position}, items={items!r}")
            )
        else:
            trace.append(
                AnnotationResult(
                    cand,
                    "unmatched",
                    f"cut at position {position}, no matching prefixes",
                )
            )
    if len(cat_candidates) > 1:
        trace.append(
            AnnotationResult(
                AnnotationCandidate(body, "catalogue_cut"),
                "rejected",
                f"ambiguous: {len(cat_candidates)} possible cuts",
            )
        )
        raise ParseError("ambiguous_catalogues", f"Multiple catalogue cuts: {body!r}")
    if cat_candidates:
        body, catalogues = cat_candidates[0][0], cat_candidates[0][1]
        catalogue_notes = cat_candidates[0][4]
    else:
        catalogues = ()
    edition_key = body
    # --- Strip trailing catalogue-like suffix when catalogue cut failed ---
    # When body ends with ", X Y Z" (no paren) and X Y Z looks like it could be
    # a catalog number, annotation stripping won't fire (requires body.endswith(")")).
    # Temporarily trim the suffix so annotations inside parens can be extracted,
    # then attempt a fallback catalogue cut using the arranger/completer's prefixes.
    trailing_suffix = ""
    if not catalogues and not body.endswith(")"):
        paren_positions = top_level_positions(body, " (")
        if paren_positions:
            last_paren = body.rfind(")", paren_positions[-1])
            # last_paren will be the matching close; find top-level comma after it
            comma_positions = top_level_positions(body, ", ")
            if comma_positions and max(comma_positions) > last_paren:
                cut = max(comma_positions)
                trailing_suffix = body[cut + 2 :]
                body = body[:cut]
    # --- Annotation stripping via RuleRegistry ---
    body, annotation_fields, annotation_trace_entries = strip_annotations(body)
    for entry in annotation_trace_entries:
        cand = AnnotationCandidate(entry["candidate"]["content"], entry["candidate"]["label"])
        trace.append(AnnotationResult(cand, entry["outcome"], entry.get("detail", "")))
    excerpt = bool(annotation_fields.get("is_excerpt", False))
    author = annotation_fields.get("text_author")
    source = annotation_fields.get("arrangement_source") or annotation_fields.get("source")
    arranger = annotation_fields.get("arranger")
    version = annotation_fields.get("version")
    version_note = annotation_fields.get("version_note")
    edition = annotation_fields.get("edition")
    source_note = annotation_fields.get("source_note")
    target = annotation_fields.get("arrangement_target")
    mode = annotation_fields.get("arrangement_mode")
    verb = annotation_fields.get("arrangement_verb") or "arranged"
    is_transcribed = annotation_fields.get("kind") == "transcribed"
    completed_by = annotation_fields.get("completed_by")
    work_state = annotation_fields.get("work_state")
    translator = annotation_fields.get("translator")
    translation_language = annotation_fields.get("translation_language")
    # --- Fallback catalogue cut: arranger/completed_by have their own prefixes ---
    # If the first catalogue cut failed and we have a trailing suffix (stripped above)
    # or body still has content, try the arranger's prefixes.
    if not catalogues and (arranger or completed_by):
        contributor = arranger or completed_by
        for identity, alt_prefixes in policy.catalogues.items():
            if contributor is not None and contributor in identity and alt_prefixes:
                # Try the trailing suffix first, then body-level comma positions
                candidate_texts = []
                if trailing_suffix:
                    candidate_texts.append(
                        (trailing_suffix, f"trailing suffix {trailing_suffix!r}")
                    )
                for position in top_level_positions(body, ", "):
                    candidate_texts.append((body[position + 2 :], f"body position {position}"))
                for text, desc in candidate_texts:
                    items = catalogue_items(text, alt_prefixes)
                    if items is not None:
                        catalogues = items
                        trace.append(
                            AnnotationResult(
                                AnnotationCandidate(text, "catalogue_cut"),
                                "applied",
                                f"cut at {desc} using arranger prefixes "
                                f"{alt_prefixes!r}, items={items!r}",
                            )
                        )
                        break
                if catalogues:
                    break
    tonality = nickname = None
    key = _KEY_PATTERN.fullmatch(body)
    if key:
        body, tonality, nickname = key.groups()
    quoted = _QUOTED_PATTERN.fullmatch(body)
    if quoted:
        body, nickname = quoted.groups()
    label = body
    if version:
        # The note keeps whatever followed the version word verbatim, including
        # its comma, so "second version, 1889" reads back unchanged and
        # "1885 version Haas edition" keeps the edition that identifies it.
        label += f" ({version} version{version_note or ''})"
    elif version_note:
        # "composer's chamber version" — the qualifier is the whole identifier.
        label += f" (composer's {version_note} version)"
    elif edition:
        # Editions are not versions; the wording comes from the tag itself.
        label += f" ({edition})"
    if work_state:
        label += f" ({work_state})"
    if translation_language and translator:
        label += f" (text translated to {translation_language} by {translator})"
    if is_transcribed:
        parts = ["transcribed"]
        if target:
            parts.append(f"for {target}")
        if source:
            parts.append(f"from {source}")
        if arranger:
            parts.append(f"by {arranger}")
        label += f" ({' '.join(parts)})"
    elif annotation_fields.get("kind") == "arrangement_of":
        # Composer's own arrangement: "arrangement of X"
        label += f" (arrangement of {source})"
    elif completed_by:
        label += f" (completed by {completed_by})"
    elif arranger:
        if mode == "for" and target:
            label += f" ({verb} for {target} by {arranger})"
        elif mode and source:
            label += f" ({verb} {mode} {source} by {arranger})"
        elif target:
            # "adapted for Piano by X" — target known but no source/mode.
            label += f" ({verb} for {target} by {arranger})"
        else:
            # arranger only, no source/mode: "arranged by X"
            label += f" ({verb} by {arranger})"
    elif source and mode:
        # arrangement_no_arranger: source known but arranger unknown
        label += f" ({verb} {mode} {target if mode == 'for' else source})"
    name, separator, instrumentation = body.partition(" for ")
    if separator and not instrumentation:
        raise ParseError("empty_instrumentation", "Missing work instrumentation.")
    work_number = extract_work_number(body)
    family = classify_family(body)
    type_name = work_type_name(body)
    # Built with keywords: the Work record has many optional fields, and a
    # positional call would silently shift every value after an inserted field.
    return Work(
        title=title,
        composer_prefix=composer_label,
        name=name,
        label=label,
        catalogues=catalogues,
        edition_key=edition_key,
        family=family,
        is_excerpt=excerpt,
        tonality=tonality,
        nickname=nickname,
        instrumentation=instrumentation if separator else None,
        text_author=author,
        arrangement_source=source,
        arranger=arranger,
        version=version,
        version_note=version_note,
        edition=edition,
        source_note=source_note,
        arrangement_target=target,
        arrangement_mode=mode,
        arrangement_verb=annotation_fields.get("arrangement_verb"),
        completed_by=completed_by,
        work_state=work_state,
        translator=translator,
        translation_language=translation_language,
        work_number=work_number,
        catalogue_notes=catalogue_notes,
        annotation_trace=tuple(trace),
        type_name=type_name,
    )


def parse_group(text: str) -> tuple[str, str]:
    match = _GROUP_PATTERN.fullmatch(text)
    if match is None:
        top_level_positions(text, ", ")  # side-effect: raises unbalanced_parentheses
        raise ParseError(
            "missing_group_instrumentation", f"Group needs an explicit instrumentation: {text!r}"
        )
    top_level_positions(match[2], ", ")
    return match[1], match[2]
