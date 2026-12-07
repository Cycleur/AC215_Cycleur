'use client';
// The route colours in use (Settings > Colours), for the cards and lists that show a route's colour. The page provides
// them; anything outside it gets the built-in palette.
import { createContext, useContext } from 'react';
import { routePalette } from './palette';

export const RouteColours = createContext(routePalette(null));
export const useRouteColours = () => useContext(RouteColours);
