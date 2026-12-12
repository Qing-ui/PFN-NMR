import {CanvasEditor, Molecule} from './vendor/openchemlib.js';

export function createEditor(element){
 return new CanvasEditor(element,{mode:'molecule'});
}

export function parseSmiles(value){return Molecule.fromSmiles(value);}
export function parseMolfile(value){return Molecule.fromMolfile(value);}
