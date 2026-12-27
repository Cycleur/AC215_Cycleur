# Build stage (Next.js requires Node >=20.9; retain the working Node 22 runtime).
FROM node:22-alpine AS build

WORKDIR /app

# Install dependencies
COPY package.json package-lock.json ./
RUN npm ci

# Copy source files
COPY . .

# Public Firebase settings are embedded by Next.js during the build.
ARG NEXT_PUBLIC_FIREBASE_API_KEY=AIzaSyB3zO2UhfeM1k1yw5oNf6NbB21Mrhf0tt8
ARG NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN=organic-victory-508017-v9.firebaseapp.com
ARG NEXT_PUBLIC_FIREBASE_PROJECT_ID=organic-victory-508017-v9
ARG NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET=organic-victory-508017-v9.firebasestorage.app
ARG NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID=962868787976
ARG NEXT_PUBLIC_FIREBASE_APP_ID=1:962868787976:web:41a367acc1539cceba4abd
# Google Analytics, for riders who allow it. Public, like the values above. Pass it empty to build a site that never sends anything.
ARG NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID=G-4JCZDEJHGF

# Build the Next.js app
# The repository has no public assets yet; COPY below still needs the directory.
RUN mkdir -p public && npm run build

# Production stage
FROM node:22-alpine AS production

WORKDIR /app

# Copy built assets from build stage
COPY --from=build /app/package.json ./package.json
COPY --from=build /app/package-lock.json ./package-lock.json
COPY --from=build /app/.next ./.next
COPY --from=build /app/public ./public

# Install only production dependencies
RUN npm ci --only=production

# Expose the listening port
EXPOSE 3000

# Run the Next.js app
CMD ["npm", "start"]
