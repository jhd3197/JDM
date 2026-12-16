<p align="center">
  <img src="images/jdm.png" width="100%" alt="JDM · Just Decode Moves. La torre sobre un montón de planillas." />
</p>

<h1 align="center">Just Decode Moves</h1>

<p align="center"><strong>Un formato de archivo sin pérdida para las partidas de <a href="https://github.com/jhd3197/Torre">Torre</a>.</strong></p>
<p align="center"><a href="../README.md">English</a> · <a href="../BENCHMARKS.md">Pruebas de compresión</a> · <a href="TORRE.md">Integración con Torre</a> · <a href="../FORMAT.md">Especificación</a></p>

Si quieres repasar una partida de tu colección, ¿por qué descomprimirlas todas? JDM nació para guardar la biblioteca de partidas de maestros de [Torre](https://torre.sh) y abrir una planilla por su nombre de archivo y número de partida. También puedes usarlo por separado con tus propios PGN.

Con **109.145 partidas** repartidas en 46 archivos, el modo de máxima compresión redujo 76,00 MB de PGN a **3,64 MB**. El archivo indexado ocupó **4,19 MB**. Ambos recuperaron los 46 originales byte por byte, incluidos los comentarios, los tiempos del reloj, las variantes y los saltos de línea.

<a href="../BENCHMARKS.md"><img src="images/size.svg" width="100%" alt="PGN 76,00 MB, gzip 23,48 MB, Zstandard 16,41 MB, XZ 15,70 MB, JDM indexado 4,19 MB y JDM de máxima compresión 3,64 MB." /></a>

El lector indexado tardó 86,12 ms en la primera consulta. Con el lector abierto, la mediana de 500 consultas locales fue de 6,2 ms. En la prueba de una sola partida ganó gzip. [Consulta los datos completos](../BENCHMARKS.md).

## Primeros pasos

Necesitas Python 3.11 o posterior, Rust 1.85 o posterior y Cargo. El siguiente ejemplo crea dos archivos PGN con 112 planillas ficticias de un club.

```sh
git clone https://github.com/jhd3197/JDM.git
cd JDM
cargo build --release --locked
python examples/club.py
python jdm.py index club-games chess-club.jdm
python jdm.py list chess-club.jdm
python jdm.py get chess-club.jdm "Club League.pgn" 42
python jdm.py verify chess-club.jdm club-games
```

La partida 42 comienza con `1. c4 Nf6 2. Nc3 g6`. La numeración empieza en uno dentro de cada archivo PGN.

## Tus propias partidas

Sustituye `partidas` por un archivo PGN o una carpeta que contenga archivos PGN. Usa nombres nuevos para los archivos y las carpetas de destino. Conserva los originales durante las pruebas.

```sh
python jdm.py pack partidas copia.jdm --dense
python jdm.py verify copia.jdm partidas
python jdm.py unpack copia.jdm restauradas
```

Para acceder a partidas individuales, crea un archivo indexado con `python jdm.py index partidas biblioteca.jdm`. [Guía de uso](USAGE.md).

## JDM en Torre

En la [versión pública de Torre](https://torre.sh) puedes usar **Importar** para abrir el PGN que extraigas con este comando.

```sh
python jdm.py get chess-club.jdm "Club League.pgn" 42 -o partida-42.pgn
```

La importación directa de JDM está en desarrollo. Con el lector opcional, el navegador abre el archivo indexado en tu dispositivo. Elige el PGN y el número de partida y añádela a la lista. Al solicitar la vista previa, el navegador envía únicamente el texto de las partidas seleccionadas.

<p align="center">
  <a href="images/torre-import.png"><img src="images/torre-import.png" width="510" alt="Torre con la partida 42 de Club League.pgn seleccionada." /></a><br />
  <sub>Versión local de desarrollo con planillas ficticias y un servicio de vista previa simulado.</sub>
</p>

[Integración con Torre](TORRE.md) · [Lector para el navegador](../web/README.md) · [Almacenamiento del análisis](../analysis/README.md)

## Cómo funciona

<img src="images/openings.svg" width="100%" alt="Tras 1.e4 e5 2.Cf3 Cc6, las blancas pueden elegir 3.Ab5, 3.Ac4 o 3.d4." />

JDM agrupa las líneas que comparten una apertura. En cada posición calcula las jugadas legales y asigna códigos más cortos a las más probables. Si solo hay una jugada legal, no necesita ningún bit para elegirla. El archivo guarda el modelo y las referencias necesarias para recuperar el orden original, incluidas las partidas repetidas.

El lector reconstruye las planillas sin conexión y sin motor de ajedrez. Los análisis de Stockfish se guardan por separado. Los archivos JDM carecen de cifrado. Usa archivos de confianza y verifica tus copias.

## Licencia

JDM se distribuye bajo la [Licencia Pública General de GNU, versión 3 exclusivamente](../LICENSE), al igual que [Torre](https://github.com/jhd3197/Torre).
