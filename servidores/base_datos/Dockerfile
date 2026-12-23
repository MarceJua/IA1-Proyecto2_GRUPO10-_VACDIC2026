FROM golang:1.25-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY *.go ./
RUN CGO_ENABLED=0 go build -o /servidor-bd .

FROM alpine:3.20
RUN adduser -D -u 10001 robotin
USER robotin
COPY --from=build /servidor-bd /servidor-bd
EXPOSE 8004
ENTRYPOINT ["/servidor-bd"]
