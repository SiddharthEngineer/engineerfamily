import desi from './data/desi.json';
import general from './data/general.json';
import sports from './data/sports.json';

export const GROUPS = [
  { name: 'Desi life', categories: desi },
  { name: 'Sports', categories: sports },
  { name: 'Family & everyday', categories: general },
];
export const CATEGORIES = GROUPS.flatMap((group) => group.categories);
