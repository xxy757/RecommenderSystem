package model

// FollowedSeat persists a user's tracked brokerage department or hot-money seat.
type FollowedSeat struct {
	SeatID    string `json:"seat_id"`
	SeatKind  string `json:"seat_kind"`
	SeatName  string `json:"seat_name"`
	Note      string `json:"note"`
	CreatedAt string `json:"created_at"`
	UpdatedAt string `json:"updated_at"`
}
