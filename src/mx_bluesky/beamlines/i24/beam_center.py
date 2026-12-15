"""Where i24's detector distance to beam centre lookup tables live.

The tables are maintained per detector in daq_configuration, from processed
data - "take values from autoprocessing results in SynchWeb", as the files themselves
put it - so a newly commissioned detector has no table until it has been collected on.

To read one, use dodal's DetectorDistanceToBeamXYConverter, which gives the beam
centre in mm or pixels at a given detector distance.
"""

from pathlib import Path

LUT_FILES_PATH = Path("/dls_sw/i24/software/daq_configuration/lookup")

EIGER_BEAM_CENTER_LUT = LUT_FILES_PATH / "DetDistToBeamXYConverterE9M.txt"
JUNGFRAU_BEAM_CENTER_LUT = LUT_FILES_PATH / "DetDistToBeamXYConverterJF9M.txt"
